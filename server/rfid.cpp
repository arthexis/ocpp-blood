// A policy is re-read for each decision. Never log credentials or names.
#ifdef OCPP_SHADOW
#include <openssl/sha.h>
#endif
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <boost/beast/websocket/detail/utf8_checker.hpp>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace {
using std::string;
using Row = std::vector<string>;
string policy;
bool required = false;
#ifdef OCPP_SHADOW
std::map<string, bool> snapshot;
bool frozen = false;
#endif

string trim(const string &s) {
    auto first = s.find_first_not_of(" \t\r\n\f\v");
    return first == string::npos ? ""
                                 : s.substr(first, s.find_last_not_of(" \t\r\n\f\v") - first + 1);
}
string lower(string s) {
    for (char &c : s)
        if ('A' <= c && c <= 'Z')
            c += 'a' - 'A';
    return s;
}

// One bounded UTF-8 CSV document, including escaped quotes and multiline names.
bool parse(const string &data, std::map<string, bool> &tags) {
    Row row;
    string field;
    bool quoted = false, ended = false, first = true;
    std::map<string, size_t> fields{{"rfid", 0}, {"name", 1}, {"enabled", 2}};
    auto consume = [&]() {
        if (row[0].starts_with("#"))
            return true;
        bool blank = true, header = false;
        for (auto &value : row) {
            if (!value.empty())
                blank = false;
            if (lower(value) == "rfid")
                header = true;
        }
        if (blank)
            return true;
        if (first && header) {
            first = false;
            fields.clear();
            for (size_t i = 0; i < row.size(); ++i) {
                auto k = lower(row[i]);
                if (k != "name" && k != "enabled" && k != "rfid")
                    return false;
                if (!fields.emplace(k, i).second)
                    return false;
            }
            return true;
        }
        first = false;
        if (row.size() > fields.size())
            return false;
        row.resize(fields.size());
        auto id = row[fields.at("rfid")];
        auto enabled = fields.contains("enabled") ? lower(row[fields.at("enabled")]) : "";
        bool allow = enabled.empty() || enabled == "true" || enabled == "1" || enabled == "yes";
        if (!allow && enabled != "false" && enabled != "0" && enabled != "no")
            return false;
        return !id.empty() && tags.emplace(id, allow).second;
    };
    for (size_t i = data.starts_with("\xef\xbb\xbf") ? 3 : 0; i <= data.size(); ++i) {
        char c = i == data.size() ? '\n' : data[i];
        if (quoted) {
            if (c != '"')
                field += c;
            else if (i + 1 < data.size() && data[i + 1] == '"') {
                field += '"';
                ++i;
            } else {
                quoted = false;
                ended = true;
            }
        } else if (c == ',' || c == '\n' || c == '\r') {
            row.push_back(trim(field));
            if (row.size() > 3)
                return false;
            field.clear();
            ended = false;
            if (c != ',') {
                if (!consume())
                    return false;
                row.clear();
            }
        } else if (ended)
            return false;
        else if (c == '"' && field.empty())
            quoted = true;
        else if (c == '"')
            return false;
        else
            field += c;
    }
    return !quoted;
}
} // namespace

void configure_rfid(const std::string &path, bool explicit_path) {
    policy = path;
    required = explicit_path;
}

#ifdef OCPP_SHADOW
// The credential is a read-only systemd snapshot, never the classic database.
bool freeze_policy(const string& path, const string& header) {
    int fd = open(path.c_str(), O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW);
    if (fd < 0) return false;
    struct stat info{};
    bool ok = !fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_size <= 262144;
    string data;
    char buf[4096];
    while (ok) {
        auto n = read(fd, buf, sizeof buf);
        if (!n) break;
        if (n < 0 || data.size()+n > 262144) { ok=false; break; }
        data.append(buf,n);
    }
    close(fd);
    if (!ok || data.size()!=size_t(info.st_size) || data.find('\0')!=string::npos ||
        !boost::beast::websocket::detail::check_utf8(data.data(),data.size())) return false;
    unsigned char digest[SHA256_DIGEST_LENGTH];
    if (!SHA256(reinterpret_cast<const unsigned char*>(data.data()),data.size(),digest))
        return false;
    string expected="RFID ";
    for (unsigned char b : digest) {
        constexpr auto hex="0123456789abcdef";
        expected += hex[b>>4];
        expected += hex[b&15];
    }
    frozen = header==expected && parse(data,snapshot);
    return frozen;
}
#endif

// 1 accepted, 0 invalid, -1 blocked (including unreadable or invalid policy).
extern "C" int32_t ocpp_rfid(const uint8_t *tag, size_t len) noexcept {
    try {
#ifdef OCPP_SHADOW
        if (frozen) {
            auto it=snapshot.find(trim(string(reinterpret_cast<const char*>(tag),len)));
            return it==snapshot.end() ? 0 : (it->second ? 1 : -1);
        }
#endif
        if (policy.empty())
            return 1;
        int fd = open(policy.c_str(), O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW);
        if (fd < 0) {
            if (errno == ENOENT && !required)
                return 1;
            required = true;
            return -1;
        }
        required = true;
        struct Guard {
            int fd;
            ~Guard() { close(fd); }
        } guard{fd};
        struct stat info{};
        if (fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_size > 262144)
            return -1;
        string data;
        char block[4096];
        for (;;) {
            auto n = read(fd, block, sizeof block);
            if (n < 0 || data.size() + n > 262144)
                return -1;
            if (n == 0)
                break;
            data.append(block, n);
        }
        if (data.size() != size_t(info.st_size) || data.find('\0') != string::npos ||
            !boost::beast::websocket::detail::check_utf8(data.data(), data.size()))
            return -1;
        std::map<string, bool> tags;
        if (!parse(data, tags))
            return -1;
        auto it = tags.find(trim(string(reinterpret_cast<const char *>(tag), len)));
        return it == tags.end() ? 0 : (it->second ? 1 : -1);
    } catch (...) {
        return -1;
    }
}
