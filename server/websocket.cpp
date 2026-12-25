// Loopback laboratory only. All sessions and timers use one Asio event loop.
#include "server.h"
#include "ledger.hpp"
#include <sys/stat.h>
#include <utility>
#include <boost/asio.hpp>
#include <boost/beast.hpp>
#include <chrono>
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

static string handle(const string& raw, const Pending& pending, const string& station, uint64_t connection) {
    // Only decimal IDs and fixed action names originate here.
    string requests = "{";
    for (const auto& [id, action] : pending) {
        if (requests.size() > 1) requests += ',';
        requests += "\"" + id + "\":\"" + action + "\"";
    }
    requests += '}';
    auto clock = utc_now();
    auto bytes = [](const string& s) { return reinterpret_cast<const uint8_t*>(s.data()); };
    uint8_t out[2048];
    auto n = ocpp_handle(bytes(raw), raw.size(), bytes(clock), clock.size(),
                         bytes(requests), requests.size(), bytes(station), station.size(),
                         connection, out, sizeof out);
    if (blood_last_trap_code() || !n || n > sizeof out)
        throw std::runtime_error("Blood dispatch failed");
    return string(reinterpret_cast<char*>(out), n);
}

static bool negotiate(const http::request<http::empty_body>& req) {
    auto path = req.target();
    if (!ws::is_upgrade(req) || req.version() != 11 || path.size() < 2 ||
        path.size() > 101 || path.front() != '/' ||
        path.substr(1).find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.") != beast::string_view::npos)
        return false;
    for (auto field : {http::field::host, http::field::sec_websocket_protocol,
                       http::field::sec_websocket_key, http::field::sec_websocket_version})
        if (req.count(field) != 1) return false;
    auto key = req[http::field::sec_websocket_key];
    if (key.size() != 24 || key.substr(22) != "==" ||
        key.substr(0,22).find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/") != beast::string_view::npos ||
        string("AQgw").find(key[21]) == string::npos) return false;
    for (auto protocol : http::token_list(req[http::field::sec_websocket_protocol]))
        if (protocol == "ocpp1.6") return true;
    return false;
}

static awaitable<void> session(tcp::socket socket, uint64_t number, bool probe) {
    Stream stream(std::move(socket));
    beast::flat_buffer buffer;
    auto& tcp_stream = stream.next_layer();
    tcp_stream.expires_after(5s);
    http::request_parser<http::empty_body> parser;
    parser.body_limit(0);
    parser.header_limit(8192);
    co_await http::async_read(tcp_stream, buffer, parser, use_awaitable);
    const auto& req = parser.get();
    if (buffer.size() || !negotiate(req)) {
        http::response<http::empty_body> bad{http::status::bad_request, 11};
        bad.keep_alive(false);
        co_await http::async_write(tcp_stream, bad, use_awaitable);
        co_return;
    }
    tcp_stream.expires_never();
    stream.set_option(ws::stream_base::timeout{5s, 30s, false});
    stream.set_option(ws::stream_base::decorator([](ws::response_type& res) {
        res.set(http::field::sec_websocket_protocol, "ocpp1.6");
    }));
    stream.read_message_max(262144);
    co_await stream.async_accept(req, use_awaitable);
    stream.text(true);
    const string station(req.target().substr(1));
    const string label = std::to_string(number) + " " + station + " ";
    std::cout << label << "connected" << std::endl;
    auto pending = std::make_shared<Pending>();
    net::steady_timer deadline(stream.get_executor());
    for (;;) {
        buffer.consume(buffer.size());
        co_await stream.async_read(buffer, use_awaitable);
        if (!stream.got_text()) {
            co_await stream.async_close(ws::close_code::unknown_data, use_awaitable);
            co_return;
        }
        auto result = handle(beast::buffers_to_string(buffer.data()), *pending, station, number);
        auto split = result.find('\n');
        auto event = result.substr(0, split);
        if (event.starts_with("result ") || event.starts_with("error ")) {
            pending->erase(event.substr(event.find(' ') + 1));
            if (pending->empty()) deadline.cancel();
        }
        std::cout << label << event << std::endl;
        if (split == string::npos) continue;
        auto response = result.substr(split + 1);
        co_await stream.async_write(net::buffer(response), use_awaitable);
        if (!probe || event != "boot") continue;
        // Lab-only exercise of CSMS-initiated CALLs. Never issue charging commands.
        probe = false;
        for (string action : {"GetConfiguration", "GetLocalListVersion"}) {
            auto id = std::to_string(number) + "-" + std::to_string(pending->size());
            pending->emplace(id, action);
            auto call = "[2,\"" + id + "\",\"" + action + "\",{}]";
            co_await stream.async_write(net::buffer(call), use_awaitable);
        }
        deadline.expires_after(3s);
        deadline.async_wait([pending, label](beast::error_code ec) {
            if (ec) return;
            for (const auto& entry : *pending)
                std::cout << label << "timeout " << entry.first << std::endl;
            pending->clear();
        });
    }
}

static awaitable<void> listen(tcp::acceptor& acceptor, bool probe) {
    auto active = std::make_shared<unsigned>(0);
    uint64_t number = 0;
    for (;;) {
        auto socket = co_await acceptor.async_accept(use_awaitable);
        if (*active >= 8) continue;
        ++*active;
        ++number;
        net::co_spawn(acceptor.get_executor(), session(std::move(socket), number, probe),
                      [active, number](std::exception_ptr error) {
            --*active;
            if (error) {
                try { std::rethrow_exception(error); }
                catch (const boost::system::system_error&) { /* Connection ended. */ }
            }
            std::cout << number << " disconnected" << std::endl;
        });
    }
}

int main(int argc, char** argv) {
    bool probe = false;
    string db;
    for (int i = 1; i < argc; ++i) {
        if (string(argv[i]) == "--probe" && !probe) probe = true;
        else if (string(argv[i]) == "--db" && db.empty() && i + 1 < argc && argv[i+1][0] == '/')
            db = argv[++i];
        else return 2;
    }
    if (!db.empty()) {
        umask(0077);
        try { open_ledger(db); }
        catch (const std::exception&) {
            std::cerr << "Cannot initialize P3 ledger" << std::endl;
            return 1;
        }
    }
    net::io_context io(1);
    tcp::acceptor acceptor(io, {net::ip::address_v4::loopback(), 0});
    std::cout << "port " << acceptor.local_endpoint().port() << std::endl;
    net::co_spawn(io, listen(acceptor, probe), [](std::exception_ptr e) {
        if (e) std::rethrow_exception(e);
    });
    io.run();
}
