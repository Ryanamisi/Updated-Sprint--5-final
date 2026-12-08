
import socket
import selectors
import types
import argparse
import json
import time

sel = selectors.DefaultSelector()

GRACE_PERIOD = 60

board = [["" for _ in range(3)] for _ in range(3)]
players = {}
scores = {"X": 0, "O": 0}
current_turn = 1
game_over = False


def send_message(sock, msg_type, payload):
    data = sel.get_key(sock).data

    message = {
        "msg_type": msg_type,
        "player_id": data.player_id,
        "payload": payload
    }

    data.outb += (json.dumps(message) + "\n").encode("utf-8")

    sel.modify(
        sock,
        selectors.EVENT_READ | selectors.EVENT_WRITE,
        data=data
    )


def broadcast(msg_type, payload):
    for player in list(players.values()):
        if player["socket"] is not None:
            send_message(player["socket"], msg_type, payload)


def game_state(result=""):
    return {
        "result": result,
        "board": board,
        "scores": scores,
        "current_turn": current_turn,
        "game_over": game_over,
        "players": {
            alias: player["status"]
            for alias, player in players.items()
        }
    }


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

    if len(players) < 2:
        return "WAITING_FOR_PLAYER"

    if any(p["socket"] is None for p in players.values()):
        return "WAITING_FOR_RECONNECT"

    if player != current_turn:
        return "OUT_OF_TURN"

    if type(row) is not int or type(col) is not int:
        return "INVALID_COORDINATES"

    if not (0 <= row <= 2 and 0 <= col <= 2):
        return "INVALID_COORDINATES"

    if board[row][col] != "":
        return "CELL_OCCUPIED"

    board[row][col] = "X" if player == 1 else "O"

    result = check_winner()

    if result is not None:
        game_over = True

        if result in scores:
            scores[result] += 1

        return result

    current_turn = 2 if current_turn == 1 else 1

    return "VALID_MOVE"


def disconnect(sock, reason):
    try:
        data = sel.get_key(sock).data
    except KeyError:
        return

    alias = data.alias

    sel.unregister(sock)
    sock.close()

    print("Connection closed:", reason, flush=True)

    if alias in players:
        player = players[alias]

        if player["socket"] is sock:
            player["socket"] = None
            player["status"] = "TEMPORARILY_DISCONNECTED"
            player["deadline"] = time.monotonic() + GRACE_PERIOD

            print(alias, "TEMPORARILY_DISCONNECTED", flush=True)
            print("Game state preserved in memory", flush=True)
            print("Board:", board, flush=True)
            print("Scores:", scores, flush=True)
            print("Current turn:", current_turn, flush=True)
            print("60-second reconnect timer started", flush=True)

            broadcast(
                "STATE_UPDATE",
                game_state(alias + " disconnected. Waiting for reconnect.")
            )


def check_timeouts():
    global game_over

    now = time.monotonic()

    for alias, player in list(players.items()):
        if (
            player["socket"] is None
            and player["deadline"] is not None
            and now >= player["deadline"]
        ):
            print("Reconnect grace period expired:", alias, flush=True)

            del players[alias]
            game_over = True

            broadcast(
                "STATE_UPDATE",
                game_state(alias + " reconnect timer expired.")
            )


def connect_player(sock, data, payload):
    global board, current_turn, game_over, scores

    alias = payload.get("player_alias", "")

    if not isinstance(alias, str) or not alias.strip():
        send_message(sock, "ERROR", {"reason": "INVALID_ALIAS"})
        return

    alias = alias.strip()

    if data.alias is not None:
        send_message(sock, "ERROR", {"reason": "ALREADY_CONNECTED"})
        return

    check_timeouts()

    if alias in players:
        player = players[alias]

        if player["socket"] is not None:
            send_message(sock, "ERROR", {"reason": "ALIAS_IN_USE"})
            return

        player["socket"] = sock
        player["status"] = "CONNECTED"
        player["deadline"] = None

        data.alias = alias
        data.player_id = player["id"]

        print(alias, "successfully reconnected", flush=True)
        print("New socket attached to existing session", flush=True)
        print("STATE_RESUME:", game_state(), flush=True)

        broadcast(
            "STATE_RESUME",
            game_state(alias + " reconnected. Game resumed.")
        )

        return

    if len(players) >= 2:
        send_message(sock, "GAME_FULL", {})
        return

    if game_over or not players:
        board = [["" for _ in range(3)] for _ in range(3)]
        scores = {"X": 0, "O": 0}
        current_turn = 1
        game_over = False

    used_ids = [p["id"] for p in players.values()]
    player_id = 1 if 1 not in used_ids else 2

    players[alias] = {
        "id": player_id,
        "socket": sock,
        "status": "CONNECTED",
        "deadline": None
    }

    data.alias = alias
    data.player_id = player_id

    print(alias, "connected as player", player_id, flush=True)

    broadcast("STATE_UPDATE", game_state(alias + " connected."))


def accept_wrapper(sock):
    conn, addr = sock.accept()
    conn.setblocking(False)

    print("Accepted connection from", addr, flush=True)

    data = types.SimpleNamespace(
        addr=addr,
        inb=b"",
        outb=b"",
        alias=None,
        player_id=None
    )

    sel.register(conn, selectors.EVENT_READ, data=data)


def service_connection(key, mask):
    sock = key.fileobj
    data = key.data

    try:
        if mask & selectors.EVENT_READ:
            recv_data = sock.recv(4096)

            if not recv_data:
                disconnect(sock, "Client disconnected (EOF)")
                return

            data.inb += recv_data

            while b"\n" in data.inb:
                message, data.inb = data.inb.split(b"\n", 1)

                try:
                    request = json.loads(message.decode("utf-8"))

                    if not isinstance(request, dict):
                        raise ValueError("Invalid message")

                    msg_type = request.get("msg_type")
                    payload = request.get("payload", {})

                    if not isinstance(payload, dict):
                        raise ValueError("Invalid payload")

                    print("Received:", request, flush=True)

                    if msg_type in ("CONNECT", "RECONNECT"):
                        connect_player(sock, data, payload)

                    elif msg_type == "MOVE":
                        if data.player_id is None:
                            send_message(
                                sock,
                                "ERROR",
                                {"reason": "CONNECT_FIRST"}
                            )
                            continue

                        row = payload.get("row")
                        col = payload.get("col")

                        result = process_move(
                            data.player_id, row, col
                        )

                        broadcast("STATE_UPDATE", game_state(result))

                    else:
                        send_message(
                            sock,
                            "ERROR",
                            {"reason": "UNKNOWN_MESSAGE"}
                        )

                except (ValueError, UnicodeDecodeError):
                    send_message(
                        sock,
                        "ERROR",
                        {"reason": "INVALID_MESSAGE"}
                    )

        if mask & selectors.EVENT_WRITE:
            if data.outb:
                sent = sock.send(data.outb)
                data.outb = data.outb[sent:]

            if not data.outb:
                sel.modify(
                    sock,
                    selectors.EVENT_READ,
                    data=data
                )

    except BlockingIOError:
        pass

    except (ConnectionResetError, BrokenPipeError) as error:
        disconnect(sock, type(error).__name__)

    except OSError as error:
        disconnect(sock, str(error))


def main():
    parser = argparse.ArgumentParser(
        description="Tic-Tac-Toe TCP Server"
    )

    parser.add_argument("-p", type=int, required=True)

    args = parser.parse_args()

    if not 1 <= args.p <= 65535:
        parser.error("Port must be between 1 and 65535")

    host = "0.0.0.0"
    port = args.p

    lsock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    lsock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

    lsock.bind((host, port))
    lsock.listen()
    lsock.setblocking(False)

    sel.register(lsock, selectors.EVENT_READ, data=None)

    print("Listening on", (host, port), flush=True)

    try:
        while True:
            check_timeouts()

            events = sel.select(timeout=0.5)

            for key, mask in events:
                if key.data is None:
                    accept_wrapper(key.fileobj)
                else:
                    service_connection(key, mask)

    except KeyboardInterrupt:
        print("Server stopped")

    finally:
        for key in list(sel.get_map().values()):
            sel.unregister(key.fileobj)
            key.fileobj.close()

        sel.close()


if __name__ == "__main__":
    main()
