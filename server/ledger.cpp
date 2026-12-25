#include "ledger.hpp"
#include <sqlite3.h>
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <string_view>
#ifdef OCPP_FAULT_TESTS
#include <cstdlib>
#endif

namespace {
using std::string;
using std::string_view;
using Handle = std::unique_ptr<sqlite3, decltype(&sqlite3_close_v2)>;
Handle db(nullptr, sqlite3_close_v2);
string run_id;

void require(bool ok) {
    if (!ok) throw std::runtime_error("ledger operation failed");
}

void exec(const char* sql) {
    require(sqlite3_exec(db.get(), sql, nullptr, nullptr, nullptr) == SQLITE_OK);
}

struct Statement {
    sqlite3_stmt* st = nullptr;
    explicit Statement(const char* sql) {
        require(sqlite3_prepare_v2(db.get(), sql, -1, &st, nullptr) == SQLITE_OK);
    }
    Statement(const Statement&) = delete;
    ~Statement() { sqlite3_finalize(st); }
    void bind(int i, string_view value) {
        require(sqlite3_bind_text(st, i, value.data(), value.size(), SQLITE_TRANSIENT) == SQLITE_OK);
    }
    void bind(int i, int64_t value) {
        require(sqlite3_bind_int64(st, i, value) == SQLITE_OK);
    }
    bool row() {
        int rc = sqlite3_step(st);
        require(rc == SQLITE_ROW || rc == SQLITE_DONE);
        return rc == SQLITE_ROW;
    }
    void done() { require(!row()); }
    string scalar() {
        require(row());
        auto text = sqlite3_column_text(st, 0);
        require(text != nullptr);
        return reinterpret_cast<const char*>(text);
    }
};

struct Write {
    Write() { exec("BEGIN IMMEDIATE"); }
    Write(const Write&) = delete;
    ~Write() {
        if (db && !sqlite3_get_autocommit(db.get()) &&
            sqlite3_exec(db.get(), "ROLLBACK", nullptr, nullptr, nullptr) != SQLITE_OK)
            db.reset(); // Never reuse a connection with uncertain transaction state.
    }
};

constexpr auto schema = R"SQL(
CREATE TABLE transactions (
 transaction_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(transaction_id BETWEEN 1 AND 2147483647),
 charger_id TEXT NOT NULL, start_identity TEXT NOT NULL,
 connector_id INTEGER NOT NULL, id_tag TEXT NOT NULL, meter_start INTEGER NOT NULL,
 started_at TEXT NOT NULL, start_received_at TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('open','stopped')), last_activity_at TEXT NOT NULL,
 meter_stop INTEGER, stopped_at TEXT, stop_received_at TEXT,
 UNIQUE(charger_id, start_identity)
) STRICT;
CREATE TABLE events (
 id INTEGER PRIMARY KEY, received_at TEXT NOT NULL, charger_id TEXT NOT NULL,
 session_id TEXT NOT NULL, action TEXT NOT NULL, unique_id TEXT NOT NULL,
 transaction_id INTEGER, payload_json TEXT NOT NULL, wire TEXT NOT NULL
) STRICT;
CREATE INDEX history ON events(charger_id, transaction_id, id);
PRAGMA application_id=1329746000;
PRAGMA user_version=1;
)SQL";

// An exact retry reuses the committed ID even if the transaction has closed.
int64_t allocate(string_view cp, string_view key, string_view frame, string_view now) {
    Statement find("SELECT transaction_id FROM transactions WHERE charger_id=? AND start_identity=?");
    find.bind(1,cp);
    find.bind(2,key);
    if (find.row()) return sqlite3_column_int64(find.st,0);
    Statement add(R"SQL(
      INSERT INTO transactions(charger_id,start_identity,connector_id,id_tag,meter_start,
                               started_at,start_received_at,state,last_activity_at)
      VALUES(?1,?2,json_extract(?3,'$[3].connectorId'),json_extract(?3,'$[3].idTag'),
             json_extract(?3,'$[3].meterStart'),json_extract(?3,'$[3].timestamp'),?4,'open',?4)
    )SQL");
    add.bind(1,cp);
    add.bind(2,key);
    add.bind(3,frame);
    add.bind(4,now);
    add.done();
    require(sqlite3_changes(db.get()) == 1);
    return sqlite3_last_insert_rowid(db.get());
}

void project(string_view cp, string_view frame, string_view now) {
    // An unassociated frame remains evidence only. First stop wins.
    Statement kind("SELECT json_extract(?1,'$[2]')");
    kind.bind(1,frame);
    auto action = kind.scalar();
    require(action == "MeterValues" || action == "StopTransaction");
    Statement update(action == "MeterValues" ? R"SQL(
      UPDATE transactions SET last_activity_at=?1
      WHERE charger_id=?3 AND transaction_id=json_extract(?2,'$[3].transactionId')
    )SQL" : R"SQL(
      UPDATE transactions SET last_activity_at=?1, state='stopped',
        meter_stop=json_extract(?2,'$[3].meterStop'),
        stopped_at=json_extract(?2,'$[3].timestamp'), stop_received_at=?1
      WHERE charger_id=?3 AND transaction_id=json_extract(?2,'$[3].transactionId')
        AND stop_received_at IS NULL
    )SQL");
    update.bind(1,now);
    update.bind(2,frame);
    update.bind(3,cp);
    update.done();
}
} // namespace

void open_ledger(const string& path) {
    sqlite3* conn = nullptr;
    int rc = sqlite3_open_v2(path.c_str(), &conn, SQLITE_OPEN_READWRITE |
                            SQLITE_OPEN_CREATE | SQLITE_OPEN_NOFOLLOW, nullptr);
    db.reset(conn);
    require(rc == SQLITE_OK);
    require(sqlite3_busy_timeout(conn, 250) == SQLITE_OK);
    exec("PRAGMA trusted_schema=OFF");
    bool fresh = Statement("PRAGMA application_id").scalar() == "0";
    if (fresh) {
        require(Statement("SELECT count(*) FROM sqlite_schema").scalar() == "0");
        require(Statement("PRAGMA user_version").scalar() == "0");
    } else {
        require(Statement("PRAGMA application_id").scalar() == "1329746000");
        auto version = Statement("PRAGMA user_version").scalar();
        require(version == "1" || version == "2");
    }
    require(Statement("PRAGMA journal_mode=WAL").scalar() == "wal");
    exec("PRAGMA synchronous=FULL");
    require(Statement("PRAGMA synchronous").scalar() == "2");
    if (fresh) {
        Write write;
        exec(schema);
        exec("COMMIT");
    }
    require(Statement("PRAGMA quick_check").scalar() == "ok");
    if (Statement("PRAGMA user_version").scalar() == "1") {
        Write migrate;
        exec("CREATE TABLE identity(source TEXT PRIMARY KEY) STRICT;"
             "INSERT INTO identity VALUES(lower(hex(randomblob(16))));"
             "PRAGMA user_version=2");
        exec("COMMIT");
    }
    require(Statement("SELECT count(*) FROM identity WHERE length(source)=32").scalar() == "1");
    run_id = Statement("SELECT lower(hex(randomblob(16)))").scalar();
}

// Blood calls this only after schema validation. No exception crosses the ABI.
// Return a positive start ID, zero for other durable events, or -1 on failure.
extern "C" int64_t ocpp_commit(const uint8_t* station, size_t station_len, uint64_t connection,
                              const uint8_t* raw, size_t raw_len, const uint8_t* normalized,
                              size_t frame_len, const uint8_t* retry, size_t key_len, int32_t denied) noexcept {
    if (!db) return -1;
    try {
        string_view cp(reinterpret_cast<const char*>(station), station_len);
        string_view frame(reinterpret_cast<const char*>(normalized), frame_len);
        string_view wire(reinterpret_cast<const char*>(raw), raw_len);
        Write write;
        auto now = Statement("SELECT strftime('%Y-%m-%dT%H:%M:%fZ','now')").scalar();
        int64_t id = 0;
        if (denied) {
            require(key_len > 0);
        } else if (key_len) {
            string_view key(reinterpret_cast<const char*>(retry), key_len);
            id = allocate(cp,key,frame,now);
        } else {
            project(cp,frame,now);
        }
        Statement append(R"SQL(
          INSERT INTO events(received_at,charger_id,session_id,action,unique_id,transaction_id,payload_json,wire)
          VALUES(?1,?2,?3,json_extract(?4,'$[2]'),json_extract(?4,'$[1]'),
                 CASE WHEN json_extract(?4,'$[2]')='StartTransaction' THEN ?5 ELSE json_extract(?4,'$[3].transactionId') END,
                 json_extract(?4,'$[3]'),?6)
        )SQL");
        append.bind(1,now);
        append.bind(2,cp);
        append.bind(3,run_id + "-" + std::to_string(connection));
        append.bind(4,frame);
        append.bind(5,id);
        append.bind(6,wire);
        append.done();
        require(sqlite3_changes(db.get()) == 1);
#ifdef OCPP_FAULT_TESTS
        if (std::getenv("DIE_BEFORE_COMMIT")) std::_Exit(81);
#endif
        exec("COMMIT");
#ifdef OCPP_FAULT_TESTS
        if (std::getenv("DIE_AFTER_COMMIT")) std::_Exit(82);
#endif
        return id;
    } catch (...) {
        return -1;
    }
}

std::string export_page(const string& path, const string& after, const string& limit) {
    for (auto s : {after, limit})
        require(!s.empty() && s.find_first_not_of("0123456789") == string::npos);
    auto count = std::stoll(limit);
    require(count >= 1 && count <= 100 && path.starts_with('/'));
    sqlite3* conn = nullptr;
    int rc = sqlite3_open_v2(path.c_str(), &conn, SQLITE_OPEN_READONLY | SQLITE_OPEN_NOFOLLOW, nullptr);
    db.reset(conn);
    require(rc == SQLITE_OK);
    exec("PRAGMA trusted_schema=OFF; BEGIN");
    require(Statement("PRAGMA application_id").scalar() == "1329746000");
    require(Statement("PRAGMA user_version").scalar() == "2");
    Statement query(
#include "export.inc"
    );
    query.bind(1, std::stoll(after));
    query.bind(2, count);
    return query.scalar();
}

#ifdef OCPP_SHADOW
#include "../shadow/replay.inc"
#endif
