
import sys
import socket
import selectors
import argparse
import json

sel = selectors.DefaultSelector()


def show_board(board):
    print("\nCurrent Board:")

    for row in board:
        print(" | ".join(cell if cell else " " for cell in row))
        print("---------")


def send_message(sock, msg_type, payload):
    request = {
        "msg_type": msg_type,
        "payload": payload
    }

    message = json.dumps(request) + "\n"
    sock.sendall(message.encode("utf-8"))


def send_move(sock, row, col):
    send_message(
        sock,
        "MOVE",
        {"row": row, "col": col}
    )


def display_response(response):
    msg_type = response.get("msg_type")
    payload = response.get("payload", {})

    print("\nMessage type:", msg_type)

    if msg_type in ("STATE_UPDATE", "STATE_RESUME"):
        if msg_type == "STATE_RESUME":
            print("Successfully reconnected to game session")
            print("Previous game state restored")

        player_id = response.get("player_id")

        if player_id is not None:
            symbol = "X" if player_id == 1 else "O"
            print("You are Player", symbol)

        print("Result:", payload.get("result"))

        show_board(payload.get("board", []))

        scores = payload.get("scores", {})

        print("Score X:", scores.get("X", 0))
        print("Score O:", scores.get("O", 0))

        turn = payload.get("current_turn")

        if payload.get("game_over"):
            print("Game over")
        elif turn is not None:
            print("Current turn:", "X" if turn == 1 else "O")

        print("Player status:", payload.get("players", {}))

    elif msg_type == "ERROR":
        print("Error:", payload.get("reason"))

    elif msg_type == "GAME_FULL":
        print("Game is full")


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

    parser.add_argument(
        "-a",
        "--alias",
        help="Player alias used for reconnection"
    )

    args = parser.parse_args()

    if not 1 <= args.p <= 65535:
        parser.error("Port must be between 1 and 65535")

    alias = args.alias

    if not alias:
        alias = input("Enter player alias: ").strip()

    if not alias:
        print("Player alias cannot be empty")
        return

    try:
        host = socket.gethostbyname(args.i)

    except socket.gaierror:
        print("Unable to resolve hostname")
        return

    print("Hostname:", args.i)
    print("Resolved IP:", host)

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    try:
        sock.settimeout(10)
        sock.connect((host, args.p))
        sock.settimeout(None)

        print("Connected to server:", host, args.p)

        send_message(
            sock,
            "CONNECT",
            {"player_alias": alias}
        )

        sel.register(sock, selectors.EVENT_READ, data="server")
        sel.register(sys.stdin, selectors.EVENT_READ, data="input")

        buffer = b""
        running = True

        print("Enter row and column (0-2), or q to quit:")

        while running:
            events = sel.select(timeout=0.5)

            for key, mask in events:
                if key.data == "server":
                    recv_data = sock.recv(4096)

                    if not recv_data:
                        print("Server connection closed")
                        running = False
                        break

                    buffer += recv_data

                    while b"\n" in buffer:
                        message, buffer = buffer.split(b"\n", 1)

                        try:
                            response = json.loads(
                                message.decode("utf-8")
                            )

                            display_response(response)

                        except (ValueError, UnicodeDecodeError):
                            print("Invalid response from server")

                    print("\nEnter row and column (0-2), or q to quit:")

                elif key.data == "input":
                    line = sys.stdin.readline()

                    if not line:
                        running = False
                        break

                    move = line.strip()

                    if move.lower() == "q":
                        running = False
                        break

                    try:
                        row, col = map(int, move.split())

                        if 0 <= row <= 2 and 0 <= col <= 2:
                            send_move(sock, row, col)
                        else:
                            print("Coordinates must be between 0 and 2")

                    except ValueError:
                        print("Enter two numbers, like 0 1")

    except KeyboardInterrupt:
        print("\nClient stopped")

    except (ConnectionResetError, BrokenPipeError):
        print("Connection to server lost")
        print("Restart client using the same alias to reconnect")

    except OSError as error:
        print("Network error:", error)

    finally:
        sel.close()
        sock.close()


if __name__ == "__main__":
    main()
