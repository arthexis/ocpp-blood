#pragma once
#include <string>

// One owner on the server event loop. No implicit default database.
void open_ledger(const std::string& path);
std::string export_page(const std::string& path, const std::string& after, const std::string& limit);
