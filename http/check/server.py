"""HTTPS servers with good and bad certificates for run.sh. Usage: server.py <dir> <first port>
Port + 0: right name. + 1: another name. + 2: another root. + 3: cuts the answer off. + 4: 700 kB."""
import socket, ssl, sys, threading
where, first = sys.argv[1], int(sys.argv[2])
answers = {0: b"HTTP/1.1 200 OK\r\n\r\nwhole", 3: b"HTTP/1.1 200 OK\r\n\r\nhal", 4: b"HTTP/1.1 200 OK\r\nContent-Length: 700000\r\n\r\n" + b"x" * 700000}
certs = {0: "right", 1: "wrong", 2: "stranger", 3: "right", 4: "right"}
def serve(n):
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    c.load_cert_chain(f"{where}/{certs[n]}.pem", f"{where}/{certs[n]}.key")
    s = socket.create_server(("::", first + n), family=socket.AF_INET6, dualstack_ipv6=True)
    while True:
        a, _ = s.accept()
        try:
            t = c.wrap_socket(a, server_side=True)
            got = b""
            while b"\r\n\r\n" not in got: got += t.recv(4096)
            t.sendall(answers.get(n, answers[0]))
            if n == 3: socket.socket(fileno=t.detach()).close()
            else: t.unwrap()
        except OSError as e: print(n, e, flush=True)
for n in certs: threading.Thread(target=serve, args=(n,)).start()
print("ready", flush=True)
