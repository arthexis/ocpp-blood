// Local, one request per connection. Reply describes admission only.
using Local = net::local::stream_protocol;

static awaitable<void> local_control(Local::acceptor &listener) {
    for (;;) {
        auto socket = std::make_shared<Local::socket>(listener.get_executor());
        co_await listener.async_accept(*socket, use_awaitable);
        struct ucred peer{};
        socklen_t size = sizeof peer;
        if (::getsockopt(socket->native_handle(), SOL_SOCKET, SO_PEERCRED, &peer, &size) ||
            size != sizeof peer || peer.uid != geteuid())
            continue;

        net::steady_timer timer(listener.get_executor(), 2s);
        timer.async_wait([socket](beast::error_code ec) {
            if (!ec) {
                beast::error_code ignored;
                socket->close(ignored);
            }
        });
        beast::error_code ec;
        net::streambuf buffer(65536);
        co_await net::async_read_until(*socket, buffer, '\n', net::redirect_error(use_awaitable, ec));
        if (ec)
            continue;
        std::istream input(&buffer);
        string line;
        std::getline(input, line);
        string reply = submit(line) + "\n";
        co_await net::async_write(*socket, net::buffer(reply), net::redirect_error(use_awaitable, ec));
    }
}

static void bind_control(Local::acceptor &listener, const string &path) {
    struct stat dir{};
    auto parent = path.substr(0, path.rfind('/'));
    if (path.empty() || path.front() != '/' || lstat(parent.c_str(), &dir) ||
        !S_ISDIR(dir.st_mode) || dir.st_uid != geteuid() || (dir.st_mode & 0077))
        throw std::runtime_error("private socket directory required");
    umask(0077);
    listener.open();
    listener.bind(Local::endpoint(path)); // Never unlink another listener or stale file.
    if (chmod(path.c_str(), 0600))
        throw std::runtime_error("socket permissions");
    listener.listen(4);
}
