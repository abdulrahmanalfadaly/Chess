"""Follow legal moves; automatically reacquire positions using visual turn cues."""
import chess

# How long an unconfirmed position must stay unchanged, so that a piece caught
# mid-animation is not mistaken for a move.
SETTLE_SECONDS = .08


def fresh_board(board_fen, turn, last_move=None):
    board = chess.Board(f"{board_fen} {'w' if turn == 'white' else 'b'} - - 0 1")
    if last_move:
        source, target = last_move
        piece = board.piece_at(target)
        if piece and piece.piece_type == chess.PAWN and abs(source-target) == 16:
            board.ep_square = (source+target)//2
    return board if board.is_valid() else None


class PositionTracker:
    def __init__(self):
        self.board = None
        self.pending = None
        self.pending_since = None
        self.repeats = 0
        self.history_known = False
        self.last_move = None
        self.turn_source = None

    def reset(self, fen=None):
        board = chess.Board(fen) if fen else None
        if board is not None and not board.is_valid():
            raise ValueError("Invalid standard chess position.")
        self.board = board
        self.pending = None
        self.repeats = 0
        self.history_known = bool(fen)
        self.last_move = None
        self.turn_source = "position" if fen else None

    def _highlighted_move(self, board_fen, last_move):
        """Match a finished move, or a move and its quick reply, to the highlights."""
        def finish(board):
            for move in board.legal_moves:
                if (move.from_square, move.to_square) == last_move:
                    candidate = board.copy()
                    candidate.push(move)
                    if candidate.board_fen() == board_fen:
                        self.last_move = board.san(move)
                        return candidate
            return None

        found = finish(self.board)
        if found is None:
            for first in list(self.board.legal_moves):
                between = self.board.copy()
                between.push(first)
                found = finish(between)
                if found is not None:
                    break
        return found

    def observe(self, board_fen, turn_hint=None, last_move=None, at=None):
        """at is the time of a live frame; without it, two equal frames are enough."""
        if self.board is not None and self.board.board_fen() == board_fen:
            turn = "white" if self.board.turn else "black"
            if turn_hint is None or turn_hint == turn:
                # Hover/selection can temporarily cover the last-move color.
                # An unchanged board must not restart its ongoing search.
                return "ready", f"{turn.title()} to move"
            changed = False
        else:
            changed = True
        if changed and self.board is not None and turn_hint and last_move:
            # The pieces and both highlighted squares agree on one legal move.
            # That cannot be a half-finished animation, so there is no need to wait.
            found = self._highlighted_move(board_fen, last_move)
            if found is not None:
                self.board, self.pending = found, None
                self.turn_source = "tracked move"
                return "ready", f"{'White' if found.turn else 'Black'} to move"
        observation = (board_fen, turn_hint)
        if observation != self.pending:
            self.pending, self.pending_since, self.repeats = observation, at, 1
            return "settling", "Reading the board…"
        self.repeats += 1
        if at is not None and self.pending_since is not None and at-self.pending_since < SETTLE_SECONDS:
            return "settling", "Reading the board…"
        if board_fen == chess.Board().board_fen():
            if self.board is None or self.board.board_fen() != board_fen:
                self.board = chess.Board()
                self.history_known = True
                self.turn_source = "starting position"
            return "ready", "White to move"
        if self.board is not None:
            if board_fen == self.board.board_fen():
                current_turn = "white" if self.board.turn else "black"
                if turn_hint and turn_hint != current_turn:
                    corrected = fresh_board(board_fen, turn_hint, last_move)
                    if corrected is not None:
                        self.board = corrected
                        self.history_known = False
                        self.turn_source = "move highlights"
                return "ready", f"{'White' if self.board.turn else 'Black'} to move"
            for move in list(self.board.legal_moves):
                candidate = self.board.copy()
                san = candidate.san(move)
                candidate.push(move)
                if candidate.board_fen() == board_fen:
                    self.board, self.last_move = candidate, san
                    self.turn_source = "tracked move"
                    return "ready", f"{'White' if candidate.turn else 'Black'} to move"
            previous = self.board.copy()
            for _ in range(min(12, len(previous.move_stack))):
                previous.pop()
                if previous.board_fen() == board_fen:
                    self.board = previous
                    self.last_move = None
                    self.turn_source = "tracked position"
                    return "ready", f"{'White' if previous.turn else 'Black'} to move"
            for first in list(self.board.legal_moves):
                candidate = self.board.copy()
                candidate.push(first)
                for second in list(candidate.legal_moves):
                    candidate.push(second)
                    if candidate.board_fen() == board_fen:
                        self.board = candidate.copy()
                        self.turn_source = "tracked moves"
                        return "ready", f"{'White' if candidate.turn else 'Black'} to move"
                    candidate.pop()
        # Recover from a midgame attachment, missed moves, or an analysis jump.
        if turn_hint:
            candidate = fresh_board(board_fen, turn_hint, last_move)
            if candidate is not None:
                self.board = candidate
                self.history_known = False
                self.turn_source = "move highlights"
                return "ready", f"{turn_hint.title()} to move"
        else:
            candidates = [fresh_board(board_fen, turn) for turn in ("white", "black")]
            valid = [candidate for candidate in candidates if candidate is not None]
            if len(valid) == 1:
                self.board = valid[0]
                self.history_known = False
                self.turn_source = "check"
                return "ready", f"{'White' if self.board.turn else 'Black'} to move"
        return "waiting_turn", "Waiting for a visible move to identify whose turn it is…"
