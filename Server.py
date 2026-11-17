
# multiconn-server.py: a multi-connection ECHO server using the SELECT mechanism

import sys
import socket
import selectors
import types
import argparse
import json

sel = selectors.DefaultSelector()

board = [["" for _ in range(3)] for _ in range(3)]
players = {}
current_turn = 1
game_over = False


def check_winner():
    lines = [
        board[0],
        board[1],
        board[2],
        [board[0][0], board[1][0], board[2][0]],
        [board[0][1], board[1][1], board[2][1]],
        [board[0][2], board[1][2], board[2][2]],
        [board[0][0], board[1][1], board[2][2]],
        [board[0][2], board[1][1], board[2][0]]
    ]

    for line in lines:
        if line[0] != "" and line[0] == line[1] == line[2]:
            return line[0]

    if all(cell != "" for row in board for cell in row):
        return "draw"

    return None


def process_move(player, row, col):
    global current_turn, game_over

    if game_over:
        return "GAME_OVER"

    if player != current_turn:
        return "OUT_OF_TURN"

    if type(row) != int or type(col) != int:
        return "INVALID_COORDINATES"

    if not (0 <= row <= 2 and 0 <= col <= 2):
        return "INVALID_COORDINATES"

    if board[row][col] != "":
        return "CELL_OCCUPIED"

    board[row][col] = "X" if player == 1 else "O"

    result = check_winner()

    if result is not None:
        game_over = True
        return result

    current_turn = 2 if current_turn == 1 else 1
    return "VALID_MOVE"


# this routine is called when the LISTENING SOCKET gets a
# connection request from a new client

def accept_wrapper(sock):
    conn, addr = sock.accept()
    print("accepted connection from", addr)
    conn.setblocking(False)

    if len(players) >= 2:
        conn.sendall(b'{"type":"GAME_FULL"}\n')
        conn.close()
        return

    player = len(players) + 1
    players[conn] = player

    data = types.SimpleNamespace(
        addr=addr,
        inb=b"",
        outb=b""
    )

    events = selectors.EVENT_READ | selectors.EVENT_WRITE
    sel.register(conn, events, data=data)

    print("Player", player, "connected")


# this routine is called when a client is ready to read or write data

def service_connection(key, mask):
    sock = key.fileobj
    data = key.data

    if mask & selectors.EVENT_READ:
        recv_data = sock.recv(1024)

        if recv_data:
            if not hasattr(data, "inb"):
                data.inb = b""

            data.inb += recv_data

            while b"\n" in data.inb:
                message, data.inb = data.inb.split(b"\n", 1)

                try:
                    request = json.loads(message.decode("utf-8"))
                    print("Received:", request)

                    if request.get("msg_type") == "MOVE":
                        player = players.get(sock)
                        payload = request.get("payload", {})
                        row = payload.get("row")
                        col = payload.get("col")

                        result = process_move(player, row, col)

                        response = {
                            "msg_type": "STATE_UPDATE",
                            "player_id": None,
                            "payload": {
                                "result": result,
                                "board": board,
                                "current_turn": current_turn
                            }
                        }

                        message_bytes = (json.dumps(response) + "\n").encode("utf-8")

                        for player_sock in list(players):
                            try:
                                player_data = sel.get_key(player_sock).data
                                player_data.outb += message_bytes
                            except KeyError:
                                pass

                except (json.JSONDecodeError, UnicodeDecodeError):
                    data.outb += (
                        json.dumps({
                            "msg_type": "ERROR",
                            "player_id": None,
                            "payload": {"reason": "INVALID_MESSAGE"}
                        }) + "\n"
                    ).encode("utf-8")

        else:
            print("closing connection to", data.addr)
            sel.unregister(sock)
            sock.close()

    if mask & selectors.EVENT_WRITE:
        if data.outb:
            print("echoing", repr(data.outb), "to", data.addr)
            sent = sock.send(data.outb)
            data.outb = data.outb[sent:]


# main program: set up the host address and port; change them if you need to

parser = argparse.ArgumentParser(
    description="Tic-Tac-Toe TCP Server"
)

parser.add_argument(
    "-p",
    type=int,
    required=True,
    help="Port number for the server"
)

args = parser.parse_args()

if not 1 <= args.p <= 65535:
    parser.error("Port must be between 1 and 65535")

host = "0.0.0.0"
port = args.p


# set up the listening socket and register it with the SELECT mechanism

lsock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
lsock.bind((host, port))
lsock.listen()
print("listening on", (host, port))
lsock.setblocking(False)
sel.register(lsock, selectors.EVENT_READ, data=None)


# the main event loop

try:
    while True:
        events = sel.select(timeout=None)

        for key, mask in events:
            if key.data is None:
                accept_wrapper(key.fileobj)
            else:
                service_connection(key, mask)

except KeyboardInterrupt:
    print("caught keyboard interrupt, exiting")

finally:
    sel.close()
