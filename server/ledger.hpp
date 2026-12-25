#pragma once
#include <string>

// One owner on the server event loop. No implicit default database.
void open_ledger(const std::string& path);
