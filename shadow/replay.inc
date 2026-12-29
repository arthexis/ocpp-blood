// Built only into ocpp-shadow. No WebSocket, operator commands or disk ledger.
#include "server.h"
#include <iostream>
#include <cstdlib>
bool freeze_policy(const string&, const string&);
#include <map>
#include <fstream>
#include <ctime>
#include <unistd.h>
#include <fcntl.h>
#include <sys/stat.h>

void configure_rfid(const string&, bool);

namespace {
using Key = std::pair<string, int64_t>;
std::map<Key, int64_t> ids;
int seen, matched, different, unmapped, unsupported, energy_checks, start_checks;

string query(const char* sql, const string& record) {
    Statement st(sql);
    st.bind(1, record);
    return st.scalar();
}

string dispatch_copy(const string& cp, const string& raw) {
    static uint8_t out[16384];
    auto bytes = [](const string& s) { return reinterpret_cast<const uint8_t*>(s.data()); };
    string now = "2000-01-01T00:00:00Z", pending = "{}";
    auto n = ocpp_handle(bytes(raw), raw.size(), bytes(now), now.size(), bytes(pending),
                         pending.size(), bytes(cp), cp.size(), 1, out, sizeof out);
    require(!blood_last_trap_code() && n && n <= sizeof out);
    string result(reinterpret_cast<char*>(out), n);
    auto pos = result.find('\n');
    require(pos != string::npos);
    return result.substr(pos + 1);
}

void replay(const string& line) {
    require(query(R"SQL(SELECT json_valid(?1) AND json_array_length(?1)=4
        AND json_type(?1,'$[0]')='integer' AND json_type(?1,'$[1]')='text'
        AND length(?1->>1) BETWEEN 1 AND 100 AND instr(?1->>1,char(0))=0
        AND json_extract(?1,'$[2][0]')=2 AND json_extract(?1,'$[3][0]') IN (3,4)
        AND json_extract(?1,'$[2][1]')=json_extract(?1,'$[3][1]'))SQL",line)=="1");
    require(query("SELECT ?1->>0",line)==std::to_string(seen+1));
    auto cp = query("SELECT ?1->>1",line);
    auto raw = query("SELECT ?1->2",line);
    auto expected = query("SELECT ?1->3",line);
    auto action = query("SELECT ?1->>2",raw);
    ++seen;
    bool timed = action=="Heartbeat" || action=="BootNotification";
    if (!timed && action!="StatusNotification" && action!="Authorize" &&
        action!="StartTransaction" && action!="MeterValues" && action!="StopTransaction") {
        ++unsupported;
        return;
    }
    if (action=="MeterValues" || action=="StopTransaction") {
        auto key = query("SELECT coalesce(json_extract(?1,'$[3].transactionId'),'')",raw);
        if (!key.empty()) {
            auto it = ids.find({cp,std::stoll(key)});
            if (it==ids.end()) { ++unmapped; return; }
            Statement rewrite("SELECT json_set(?1,'$[3].transactionId',?2)");
            rewrite.bind(1,raw);
            rewrite.bind(2,it->second);
            raw = rewrite.scalar();
        }
    }
    auto actual = dispatch_copy(cp, raw);
    if (query("SELECT coalesce(json_extract(?1,'$[2]'),'')",actual)=="InternalError")
        throw std::runtime_error("shadow ledger failed");
    if (timed) {
        for (auto* r : {&expected,&actual}) {
            if (query("SELECT ?1->>0",*r)=="3") {
                require(query("SELECT julianday(json_extract(?1,'$[2].currentTime')) IS NOT NULL",*r)=="1");
                *r = query("SELECT json_remove(?1,'$[2].currentTime')",*r);
            }
        }
    }
    if (action=="StartTransaction") {
        auto accepted = [](const string& r) {
            return query("SELECT coalesce(json_extract(?1,'$[2].idTagInfo.status'),'')",r)=="Accepted";
        };
        if (accepted(expected) && accepted(actual)) {
            auto tx = [](const string& r) {
                require(query("SELECT json_type(?1,'$[2].transactionId')='integer'",r)=="1");
                return std::stoll(query("SELECT json_extract(?1,'$[2].transactionId')",r));
            };
            auto a = tx(expected), b = tx(actual);
            require(a>0 && b>0);
            Statement start_meter(R"SQL(SELECT count(*) FROM transactions
                WHERE charger_id=?1 AND transaction_id=?2
                AND json_type(?3,'$[3].meterStart')='integer'
                AND meter_start=json_extract(?3,'$[3].meterStart'))SQL");
            start_meter.bind(1,cp);
            start_meter.bind(2,static_cast<int64_t>(b));
            start_meter.bind(3,raw);
            if (start_meter.scalar()!="1") { ++different; return; }
            ++start_checks;
            for (const auto& [key,id] : ids)
                if (id==b && key!=Key(cp,a)) { ++different; return; }
            if (ids.emplace(Key(cp,a),b).first->second!=b) { ++different; return; }
            actual = query("SELECT json_remove(?1,'$[2].transactionId')",actual);
            expected = query("SELECT json_remove(?1,'$[2].transactionId')",expected);
        }
    }
    // Compare complete JSON trees independent of object key order.
    Statement same(R"SQL(WITH a AS (SELECT fullkey,type,atom FROM json_tree(?1)),
                               b AS (SELECT fullkey,type,atom FROM json_tree(?2))
        SELECT NOT EXISTS(SELECT * FROM a EXCEPT SELECT * FROM b)
           AND NOT EXISTS(SELECT * FROM b EXCEPT SELECT * FROM a))SQL");
    same.bind(1,expected);
    same.bind(2,actual);
    bool equal = same.scalar()=="1";
    if (action=="StopTransaction" && query("SELECT ?1->>0",actual)=="3") {
        Statement check_meter(R"SQL(SELECT count(*) FROM transactions
            WHERE charger_id=?1 AND transaction_id=json_extract(?2,'$[3].transactionId')
            AND json_type(?2,'$[3].meterStop')='integer'
            AND meter_stop=json_extract(?2,'$[3].meterStop') AND state='stopped')SQL");
        check_meter.bind(1,cp);
        check_meter.bind(2,raw);
        equal &= check_meter.scalar()=="1";
        ++energy_checks;
    }
    if (equal) ++matched; else ++different;
}
} // namespace

int main(int argc, char** argv) {
    bool live = argc==2 && string(argv[1])=="--live";
#ifdef OCPP_ABSENT_V1
    bool absent = argc==2 && string(argv[1])=="--live-absent-v1";
    live |= absent;
#endif
    bool pipe = argc==2 && string(argv[1])=="--pipe";
    bool paired = argc==3 && string(argv[1])=="--paired" && argv[2][0]=='/';
    if (!paired && !live && !pipe && argc!=1 && !(argc==3 && string(argv[1])=="--rfid" && argv[2][0]=='/')) return 2;
    if (argc==3 && !paired) configure_rfid(argv[2],true);
    try {
        if (live) {
            constexpr auto path = "/run/ocpp-blood-shadow/in";
            require(mkfifo(path,0600)==0 && chmod(path,0620)==0);
            int fd = open(path,O_RDONLY|O_NOFOLLOW);
            require(fd>=0 && dup2(fd,STDIN_FILENO)>=0);
            if (fd!=STDIN_FILENO) close(fd);
            require(unlink(path)==0);
        }
        if (live || paired) {
            const char* dir = std::getenv("CREDENTIALS_DIRECTORY");
#ifdef OCPP_ABSENT_V1
            if (absent) {
                // Explicit two-sided opt-in. No credential fallback or CSV parsing.
                require(!dir);
                char marker[32];
                require(bool(std::cin.getline(marker,sizeof marker)) &&
                        std::cin.gcount()==sizeof("RFID ABSENT-V1") &&
                        string(marker)=="RFID ABSENT-V1");
                // Unconfigured, memory-only replay accepts all, like classic absence.
            } else
#endif
            {
                require(paired || (dir && dir[0]=='/'));
                string path = paired ? string(argv[2]) : string(dir)+"/rfid.csv";
                char header[80];
                require(bool(std::cin.getline(header,sizeof header)) && std::cin.gcount()==70);
                require(freeze_policy(path,header));
            }
            pipe = true;
        }
        sqlite3* memory = nullptr;
        require(sqlite3_open(":memory:",&memory)==SQLITE_OK);
        db.reset(memory);
        exec("PRAGMA temp_store=MEMORY; PRAGMA trusted_schema=OFF; PRAGMA max_page_count=2048");
        exec(schema);
        run_id = "shadow";
        char line[4096];
        size_t bytes = 0;
        bool complete = false;
        while (std::cin.getline(line,sizeof line)) {
            auto n = std::cin.gcount();
            require(!std::cin.eof() && n>1 && size_t(n-1)==string_view(line).size());
            if ((live || pipe) && string(line)=="END "+std::to_string(seen)) {
                complete = true;
                break;
            }
            bytes += n;
            require(seen<4096 && bytes<=2097152);
            replay(line);
        }
        require(((live || pipe) ? complete : std::cin.eof()) && !std::cin.bad() && seen>0);
        require(Statement("PRAGMA integrity_check").scalar()=="ok");
    } catch (...) {
        std::cerr << "invalid or incomplete shadow window\n";
        return 2;
    }
    // ru_maxrss can include the forked parent's high water before exec.
    // Linux VmHWM belongs to this executable's address space.
    std::ifstream status("/proc/self/status");
    string tag;
    long peak = 0;
    while (status >> tag) {
        if (tag=="VmHWM:") { status >> peak; break; }
        std::getline(status,tag);
    }
    timespec cpu{};
    if (peak<=0 || clock_gettime(CLOCK_PROCESS_CPUTIME_ID,&cpu)) return 2;
    auto micros = cpu.tv_sec*1000000LL + cpu.tv_nsec/1000;
    std::cout << "{\"seen\":" << seen << ",\"matched\":" << matched
              << ",\"different\":" << different << ",\"unmapped\":" << unmapped
              << ",\"unsupported\":" << unsupported << ",\"meter_checks\":" << energy_checks
              << ",\"start_meter_checks\":" << start_checks
              << ",\"peak_kib\":" << peak << ",\"cpu_us\":" << micros << "}" << std::endl;
    return different || unmapped || unsupported ? 1 : 0;
}
