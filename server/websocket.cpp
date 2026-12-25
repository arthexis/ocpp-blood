// Loopback laboratory only. All sessions and timers use one Asio event loop.
#include "server.h"
#include "ledger.hpp"
#include <sys/stat.h>
#include <utility>
#include <boost/asio.hpp>
#include <boost/beast.hpp>
#include <chrono>
#include <deque>
#include <unistd.h>

void configure_rfid(const std::string &, bool);
#include <ctime>
#include <iostream>
#include <map>
#include <memory>
#include <string>

namespace net = boost::asio;
namespace beast = boost::beast;
namespace http = beast::http;
namespace ws = beast::websocket;
using tcp = net::ip::tcp;
using namespace std::chrono_literals;
using net::awaitable;
using net::use_awaitable;
using std::string;
using Stream = ws::stream<beast::tcp_stream, false>;
using Pending = std::map<string, string>;

static string utc_now() {
    const auto now = std::time(nullptr);
    std::tm t{};
    char buf[32];
    if (!gmtime_r(&now, &t) || !std::strftime(buf, sizeof buf, "%FT%TZ", &t))
        throw std::runtime_error("clock unavailable");
    return buf;
}

static string handle(const string &raw, const Pending &pending, const string &station,
                     uint64_t connection) {
    // Only decimal IDs and fixed action names originate here.
    string requests = "{";
    for (const auto &[id, action] : pending) {
        if (requests.size() > 1)
            requests += ',';
        requests += "\"" + id + "\":\"" + action + "\"";
    }
    requests += '}';
    auto clock = utc_now();
    auto bytes = [](const string &s) { return reinterpret_cast<const uint8_t *>(s.data()); };
    static thread_local uint8_t out[262144 + 128];
    auto n =
        ocpp_handle(bytes(raw), raw.size(), bytes(clock), clock.size(), bytes(requests),
                    requests.size(), bytes(station), station.size(), connection, out, sizeof out);
    if (blood_last_trap_code() || !n || n > sizeof out)
        return "invalid";
    return string(reinterpret_cast<char *>(out), n);
}

static bool negotiate(const http::request<http::empty_body> &req) {
    auto path = req.target();
    if (!ws::is_upgrade(req) || req.version() != 11 || path.size() < 2 || path.size() > 101 ||
        path.front() != '/' ||
        path.substr(1).find_first_not_of(
            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.") !=
            beast::string_view::npos)
        return false;
    for (auto field : {http::field::host, http::field::sec_websocket_protocol,
                       http::field::sec_websocket_key, http::field::sec_websocket_version})
        if (req.count(field) != 1)
            return false;
    auto key = req[http::field::sec_websocket_key];
    if (key.size() != 24 || key.substr(22) != "==" ||
        key.substr(0, 22).find_first_not_of(
            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/") !=
            beast::string_view::npos ||
        string("AQgw").find(key[21]) == string::npos)
        return false;
    for (auto protocol : http::token_list(req[http::field::sec_websocket_protocol]))
        if (protocol == "ocpp1.6")
            return true;
    return false;
}

// A single event loop serializes writes. Only the optional local controller
// can submit operator commands, and only to a booted connection number.
struct Peer : std::enable_shared_from_this<Peer> {
    Stream stream;
    Pending pending;
    net::steady_timer deadline;
    std::deque<string> writes;
    string label;
    bool ready = false, smart = false, closed = false;
    uint64_t serial = 0;

    explicit Peer(tcp::socket socket)
        : stream(std::move(socket)), deadline(stream.get_executor()) {}

    void shutdown() {
        if (closed)
            return;
        closed = true;
        deadline.cancel();
        for (const auto &[id, action] : pending)
            std::cout << label << "disconnected " << id << std::endl;
        pending.clear();
        beast::error_code ec;
        stream.next_layer().socket().close(ec);
    }

    void flush() {
        stream.async_write(net::buffer(writes.front()),
                           [self = shared_from_this()](beast::error_code ec, size_t) {
                               if (ec)
                                   return self->shutdown();
                               self->writes.pop_front();
                               if (!self->closed && !self->writes.empty())
                                   self->flush();
                           });
    }
    void send(string msg) {
        if (closed || writes.size() >= 16)
            return shutdown();
        writes.push_back(std::move(msg));
        if (writes.size() == 1)
            flush();
    }
    void expire() {
        deadline.expires_after(3s);
        deadline.async_wait([weak = weak_from_this()](beast::error_code ec) {
            auto p = weak.lock();
            if (ec || !p)
                return;
            for (const auto &[id, action] : p->pending)
                std::cout << p->label << "timeout " << id << std::endl;
            p->pending.clear();
            if (!p->writes.empty())
                p->shutdown();
        });
    }
    string command(const string &action, const string &payload) {
        auto refuse = [&](const char *reason) {
            std::cout << label << "refused " << reason << std::endl;
            return string("refused ") + reason;
        };
        if (!ready || closed)
            return refuse("not_ready");
        if (!pending.empty() || !writes.empty())
            return refuse("busy");
        if (action.empty() || action.size() > 48 ||
            action.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ") !=
                string::npos)
            return refuse("invalid");
        auto id = "cmd-" + std::to_string(++serial);
        auto raw = "[2,\"" + id + "\",\"" + action + "\"," + payload + "]";
        auto decision = ocpp_admit(reinterpret_cast<const uint8_t *>(raw.data()), raw.size());
        if (blood_last_trap_code() || (decision != 1 && decision != 2))
            return refuse("invalid");
        if (decision == 2 && !smart)
            return refuse("smart_unconfirmed");
        if (action == "GetConfiguration")
            smart = false;
        pending.emplace(id, action);
        send(std::move(raw));
        expire();
        std::cout << label << "sent " << id << " " << action << std::endl;
        return "sent " + id;
    }
    void observe(const string &event) {
        if (event == "boot") {
            ready = true;
            smart = false;
            if (!pending.empty()) {
                deadline.cancel();
                for (const auto &[id, action] : pending)
                    std::cout << label << "superseded " << id << std::endl;
                pending.clear();
            }
        }
        if (!event.starts_with("result ") && !event.starts_with("error "))
            return;
        auto pos = event.find(' ') + 1;
        auto end = event.find(' ', pos);
        auto it = pending.find(event.substr(pos, end - pos));
        if (it == pending.end())
            return;
        if (it->second == "GetConfiguration")
            smart = event.starts_with("result ") && end != string::npos &&
                    event.substr(end + 1) == "smart";
        pending.erase(it);
        if (pending.empty())
            deadline.cancel();
    }
};

static std::map<string, std::weak_ptr<Peer>> peers;

static string submit(const string &line) {
    auto first = line.find(' ');
    auto last = line.find(' ', first == string::npos ? 0 : first + 1);
    auto it = peers.find(line.substr(0, first));
    auto p = it == peers.end() ? nullptr : it->second.lock();
    if (!p || first == string::npos || last == string::npos) {
        std::cout << "control refused target" << std::endl;
        return "refused target";
    }
    return p->command(line.substr(first + 1, last - first - 1), line.substr(last + 1));
}

#include "control.inc"

static awaitable<void> control(net::io_context &io) {
    net::posix::stream_descriptor input(io, ::dup(STDIN_FILENO));
    net::streambuf buffer(65536);
    for (;;) {
        beast::error_code ec;
        co_await net::async_read_until(input, buffer, '\n', net::redirect_error(use_awaitable, ec));
        if (ec) {
            std::cout << "control closed" << std::endl;
            co_return;
        }
        string line;
        std::istream in(&buffer);
        std::getline(in, line);
        submit(line);
    }
}

static awaitable<void> session(tcp::socket socket, uint64_t number, bool probe) {
    auto peer = std::make_shared<Peer>(std::move(socket));
    auto &stream = peer->stream;
    beast::flat_buffer buffer;
    auto &tcp_stream = stream.next_layer();
    tcp_stream.expires_after(5s);
    http::request_parser<http::empty_body> parser;
    parser.body_limit(0);
    parser.header_limit(8192);
    co_await http::async_read(tcp_stream, buffer, parser, use_awaitable);
    const auto &req = parser.get();
    if (buffer.size() || !negotiate(req)) {
        http::response<http::empty_body> bad{http::status::bad_request, 11};
        bad.keep_alive(false);
        co_await http::async_write(tcp_stream, bad, use_awaitable);
        co_return;
    }
    tcp_stream.expires_never();
    stream.set_option(ws::stream_base::timeout{5s, 30s, false});
    stream.set_option(ws::stream_base::decorator(
        [](ws::response_type &res) { res.set(http::field::sec_websocket_protocol, "ocpp1.6"); }));
    stream.read_message_max(262144);
    co_await stream.async_accept(req, use_awaitable);
    stream.text(true);
    const string station(req.target().substr(1));
    const string label = std::to_string(number) + " " + station + " ";
    peer->label = label;
    peers[std::to_string(number)] = peer;
    struct Cleanup {
        Peer &peer;
        uint64_t number;
        ~Cleanup() {
            peers.erase(std::to_string(number));
            peer.shutdown();
        }
    } cleanup{*peer, number};
    std::cout << label << "connected" << std::endl;
    auto &pending = peer->pending;
    for (;;) {
        buffer.consume(buffer.size());
        co_await stream.async_read(buffer, use_awaitable);
        if (!stream.got_text()) {
            co_await stream.async_close(ws::close_code::unknown_data, use_awaitable);
            co_return;
        }
        auto result = handle(beast::buffers_to_string(buffer.data()), pending, station, number);
        auto split = result.find('\n');
        auto event = result.substr(0, split);
        peer->observe(event);
        std::cout << label << event << std::endl;
        if (split == string::npos)
            continue;
        auto response = result.substr(split + 1);
        peer->send(std::move(response));
        if (!probe || event != "boot")
            continue;
        // Lab-only exercise of CSMS-initiated CALLs. Never issue charging commands.
        probe = false;
        for (string action : {"GetConfiguration", "GetLocalListVersion"}) {
            auto id = std::to_string(number) + "-" + std::to_string(pending.size());
            pending.emplace(id, action);
            auto call = "[2,\"" + id + "\",\"" + action + "\",{}]";
            peer->send(std::move(call));
        }
        peer->expire();
    }
}

static awaitable<void> listen(tcp::acceptor &acceptor, bool probe) {
    auto active = std::make_shared<unsigned>(0);
    uint64_t number = 0;
    for (;;) {
        auto socket = co_await acceptor.async_accept(use_awaitable);
        if (*active >= 8)
            continue;
        ++*active;
        ++number;
        net::co_spawn(acceptor.get_executor(), session(std::move(socket), number, probe),
                      [active, number](std::exception_ptr error) {
                          --*active;
                          if (error) {
                              try {
                                  std::rethrow_exception(error);
                              } catch (
                                  const boost::system::system_error &) { /* Connection ended. */
                              }
                          }
                          std::cout << number << " disconnected" << std::endl;
                      });
    }
}

int main(int argc, char **argv) {
    bool probe = false;
    string db, policy, endpoint;
    if (argc == 5 && string(argv[1]) == "--export") {
        try {
            std::cout << export_page(argv[2], argv[3], argv[4]) << std::endl;
            return std::cout ? 0 : 1;
        } catch (const std::exception &) {
            std::cerr << "Invalid export request or ledger" << std::endl;
            return 1;
        }
    }
    bool commands = false;
    for (int i = 1; i < argc; ++i) {
        if (string(argv[i]) == "--probe" && !probe)
            probe = true;
        else if (string(argv[i]) == "--control" && !commands)
            commands = true;
        else if (string(argv[i]) == "--socket" && endpoint.empty() && i + 1 < argc &&
                 argv[i + 1][0] == '/')
            endpoint = argv[++i];
        else if (string(argv[i]) == "--rfid" && policy.empty() && i + 1 < argc &&
                 argv[i + 1][0] == '/')
            policy = argv[++i];
        else if (string(argv[i]) == "--db" && db.empty() && i + 1 < argc && argv[i + 1][0] == '/')
            db = argv[++i];
        else
            return 2;
    }
    if (commands + probe + !endpoint.empty() > 1)
        return 2;
    const bool explicit_path = !policy.empty();
    if (!explicit_path && !db.empty())
        policy = db.substr(0, db.rfind('/') + 1) + "rfid.csv";
    if (!db.empty() && policy == db)
        return 2;
    configure_rfid(policy, explicit_path);
    if (!db.empty()) {
        umask(0077);
        try {
            open_ledger(db);
        } catch (const std::exception &) {
            std::cerr << "Cannot initialize P3 ledger" << std::endl;
            return 1;
        }
    }
    net::io_context io(1);
    Local::acceptor local(io);
    if (!endpoint.empty()) {
        try {
            bind_control(local, endpoint);
        } catch (const std::exception &) {
            std::cerr << "Cannot bind private control socket" << std::endl;
            return 1;
        }
        net::co_spawn(io, local_control(local), [](std::exception_ptr e) {
            if (e) std::rethrow_exception(e);
        });
    }
    tcp::acceptor acceptor(io, {net::ip::address_v4::loopback(), 0});
    std::cout << "port " << acceptor.local_endpoint().port() << std::endl;
    net::co_spawn(io, listen(acceptor, probe), [](std::exception_ptr e) {
        if (e)
            std::rethrow_exception(e);
    });
    if (commands)
        net::co_spawn(io, control(io), [](std::exception_ptr e) {
            if (e)
                std::rethrow_exception(e);
        });
    io.run();
}
