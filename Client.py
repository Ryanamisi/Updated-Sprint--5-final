
import sys
import socket
import selectors
import types
import argparse
import json

sel = selectors.DefaultSelector()


def start_connections(host, port, num_conns):
    server_addr = (host, port)

    for i in range(num_conns):
        connid = i + 1
        print("starting connection", connid, "to", server_addr)

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setblocking(False)
        sock.connect_ex(server_addr)

        data = types.SimpleNamespace(
            connid=connid,
            inb=b"",
            outb=b"",
            connected=True
        )

        events = selectors.EVENT_READ | selectors.EVENT_WRITE
        sel.register(sock, events, data=data)


def show_board(board):
    print("\nCurrent Board:")

    for row in board:
        print(" | ".join(cell if cell else " " for cell in row))
        print("---------")


def send_move(sock, data, row, col):
    request = {
        "msg_type": "MOVE",
        "payload": {
            "row": row,
            "col": col
        }
    }

    message = json.dumps(request) + "\n"
    data.outb += message.encode("utf-8")


def service_connection(key, mask):
    sock = key.fileobj
    data = key.data

    if mask & selectors.EVENT_READ:
        recv_data = sock.recv(1024)

        if recv_data:
            data.inb += recv_data

            while b"\n" in data.inb:
                message, data.inb = data.inb.split(b"\n", 1)

                try:
                    response = json.loads(message.decode("utf-8"))
                    print("\nServer response:", response)

                    msg_type = response.get("msg_type")
                    payload = response.get("payload", {})

                    if msg_type == "STATE_UPDATE":
                        result = payload.get("result")
                        board = payload.get("board", [])
                        current_turn = payload.get("current_turn")

                        print("Result:", result)
                        show_board(board)
                        print("Current turn:", current_turn)

                    elif msg_type == "ERROR":
                        print("Error:", payload.get("reason"))

                    elif msg_type == "GAME_FULL":
                        print("Game is full")

                except (json.JSONDecodeError, UnicodeDecodeError):
                    print("Invalid response from server")

        else:
            print("Connection closed")
            sel.unregister(sock)
            sock.close()
            data.connected = False
            return

    if mask & selectors.EVENT_WRITE:
        if data.outb:
            sent = sock.send(data.outb)
            data.outb = data.outb[sent:]


def main():
    parser = argparse.ArgumentParser(
        description="Tic-Tac-Toe TCP Client"
    )

    parser.add_argument(
        "-i",
        required=True,
        help="Server DNS hostname or IP address"
    )

    parser.add_argument(
        "-p",
        type=int,
        required=True,
        help="Server port number"
    )

    args = parser.parse_args()

    if not 1 <= args.p <= 65535:
        parser.error("Port must be between 1 and 65535")

    try:
        host = socket.gethostbyname(args.i)
    except socket.gaierror:
        print("Unable to resolve hostname")
        sys.exit(1)

    port = args.p
    num_conns = 1

    start_connections(host, port, num_conns)

    try:
        while sel.get_map():
            events = sel.select(timeout=0.5)

            for key, mask in events:
                service_connection(key, mask)

            for key in list(sel.get_map().values()):
                data = key.data

                if not data.connected:
                    continue

                if data.outb:
                    continue

                move = input(
                    "\nEnter row and column (0-2), or q to quit: "
                ).strip()

                if move.lower() == "q":
                    sel.unregister(key.fileobj)
                    key.fileobj.close()
                    break

                try:
                    row, col = map(int, move.split())

                    if 0 <= row <= 2 and 0 <= col <= 2:
                        send_move(key.fileobj, data, row, col)
                    else:
                        print("Coordinates must be between 0 and 2")

                except ValueError:
                    print("Enter two numbers, like 0 1")

    except KeyboardInterrupt:
        print("\nClient stopped")

    finally:
        for key in list(sel.get_map().values()):
            sel.unregister(key.fileobj)
            key.fileobj.close()

        sel.close()


if __name__ == "__main__":
    main()
