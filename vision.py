"""Screen-space checkerboard detection and background-independent piece matching."""
from pathlib import Path
from collections import Counter
import cv2
import numpy as np
import chess

SYMBOLS = "PNBRQKpnbrqk"


def grid_samples(image, rect):
    x, y, size = rect
    cell = size / 8
    offsets = (np.arange(8)[:, None] + np.array((.12, .88))) * cell
    rows = np.minimum(image.shape[0]-1, (y+offsets).astype(int))
    cols = np.minimum(image.shape[1]-1, (x+offsets).astype(int))
    points = image[rows[:, None, :, None], cols[None, :, None, :]].reshape(64, 4, 3).astype(np.float32)
    # The median of four samples is the mean of the middle two.
    return (points.sum(axis=1) - points.min(axis=1) - points.max(axis=1)) / 2


def grid_score(image, rect):
    x, y, size = rect
    if size < 144 or x < 0 or y < 0 or x+size > image.shape[1]+1 or y+size > image.shape[0]+1:
        return 0.0
    samples = grid_samples(image, rect)
    parity = np.array([(r+c) % 2 for r in range(8) for c in range(8)])
    centers = [np.median(samples[parity == k], axis=0) for k in (0,1)]
    separation = np.linalg.norm(centers[0]-centers[1])
    if separation < 25:
        return 0.0
    distance = np.linalg.norm(samples-np.array(centers)[parity], axis=1)
    return float(np.mean(distance < max(22, separation*.23)))


def floating_board_regions(image):
    """Find main-window and popup slate outlines; color matches static/style.css."""
    mask = cv2.inRange(image, (74, 54, 34), (122, 102, 82))
    if cv2.countNonZero(mask) < 200:
        return []  # Far too few pixels for an outline; skip the contour search.
    # JPEG chroma subsampling can break a thin outline after screen downscaling.
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    regions = []
    for contour in contours:
        x, y, width, height = cv2.boundingRect(contour)
        if min(width, height) >= 100 and .95 < width/height < 1.05 and cv2.contourArea(contour) > width*height*.85:
            regions.append((x, y, width, height))
    return regions


def is_floating_board(image, rect, regions=None):
    """Reject the mirror and partial grids shifted a row outside its frame."""
    x, y, size = rect
    for left, top, width, height in floating_board_regions(image) if regions is None else regions:
        overlap = max(0, min(x+size, left+width)-max(x, left)) * max(0, min(y+size, top+height)-max(y, top))
        if overlap > size*size*.5:
            return True
    return False


def detect_board(image):
    """Locate 8x8 alternating backgrounds, allowing pieces and two move highlights."""
    excluded = floating_board_regions(image)
    scale = min(1., 1280/image.shape[1])
    small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    pixels = small[::4, ::4].reshape(-1, 3)
    quant = (pixels // 24).astype(np.int32)
    codes = quant[:,0] + quant[:,1]*11 + quant[:,2]*121
    colors = Counter(codes.tolist()).most_common(16)
    cells = []
    for code, count in colors:
        if count < 30:
            continue
        color = np.median(pixels[codes == code], axis=0)
        mask = cv2.inRange(small, np.maximum(color-18, 0), np.minimum(color+18, 255))
        mask = cv2.erode(mask, np.ones((3,3), np.uint8))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x,y,w,h = cv2.boundingRect(contour)
            if 17 <= w <= min(small.shape[:2])/7 and .92 < w/max(1,h) < 1.08 and cv2.contourArea(contour) > w*h*.40:
                cells.append((x-1,y-1,(w+h)/2+2))
    # The most common square sizes are strongest candidates; examine one square per area.
    frequencies = Counter(round(c[2]/2)*2 for c in cells)
    cells.sort(key=lambda c: frequencies[round(c[2]/2)*2], reverse=True)
    visited, best, best_score = set(), None, 0
    for x,y,cell in cells[:90]:
        for row in range(8):
            for col in range(8):
                rect = (round(x-col*cell), round(y-row*cell), round(cell*8))
                key = tuple(round(v/4) for v in rect)
                if key in visited:
                    continue
                visited.add(key)
                score = grid_score(small, rect)
                if score > best_score or score >= .968:
                    candidate = refine_board(image, tuple(round(v/scale) for v in rect))
                    if is_floating_board(image, candidate, excluded):
                        continue
                    if score > best_score:
                        best, best_score = candidate, score
                if score >= .968:
                    return candidate
    return best if best_score >= .84 else None


def refine_board(image, rect):
    """Fit the seven internal grid edges so resizing cannot drift the crop."""
    x,y,size = rect
    cell = size/8
    refined = []
    for axis, start, other in ((1,x,y),(0,y,x)):
        cross = np.array([round(other+(row+fraction)*cell) for row in range(8)
                          for fraction in (.06,.12,.88,.94)])
        cross = np.clip(cross, 0, image.shape[1-axis]-1)
        edges = []
        for line in range(1,8):
            center = start+line*cell
            candidates = np.arange(max(1,round(center-cell*.16)),min(image.shape[axis]-1,round(center+cell*.16)+1))
            if not len(candidates):
                return rect
            if axis == 1:
                difference = image[cross[:,None],candidates].astype(float)-image[cross[:,None],candidates-1]
            else:
                difference = image[candidates[:,None],cross].astype(float)-image[candidates[:,None]-1,cross]
                difference = np.swapaxes(difference,0,1)
            strength = np.median(np.max(np.abs(difference),axis=2),axis=0)
            edges.append(candidates[np.argmax(strength)])
        step, origin = np.polyfit(np.arange(1,8),edges,1)
        if abs(step-cell) > cell*.08:
            return rect
        refined.append((origin, step))
    result = (round(refined[0][0]),round(refined[1][0]),round((refined[0][1]+refined[1][1])*4))
    return result if grid_score(image,result) >= grid_score(image,rect)-.04 else rect


def split_cells(image, rect):
    x,y,size = rect
    board = image[max(0,y):y+size, max(0,x):x+size]
    if board.size == 0:
        raise ValueError("Board selection is outside the captured screen.")
    board = cv2.resize(board, (512,512), interpolation=cv2.INTER_AREA)
    return [board[r*64:(r+1)*64, c*64:(c+1)*64] for r in range(8) for c in range(8)]


def feature(cell):
    cell = cv2.resize(cell, (64,64), interpolation=cv2.INTER_AREA)
    corners = np.concatenate([cell[4:10,4:10].reshape(-1,3), cell[4:10,54:60].reshape(-1,3),
                              cell[54:60,4:10].reshape(-1,3), cell[54:60,54:60].reshape(-1,3)])
    bg = np.median(corners, axis=0)
    mask = (np.max(np.abs(cell.astype(float)-bg), axis=2) > 32).astype(np.uint8)
    mask[:4] = 0; mask[-4:] = 0; mask[:,:4] = 0; mask[:,-4:] = 0
    # Board coordinates can touch a piece's base; ignore their corner patches
    # in both captured cells and reference templates before finding components.
    mask[:17,:12] = 0
    mask[48:,48:] = 0
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    cleaned = np.zeros_like(mask)
    for index in range(1,count):
        x,y,w,h,area = stats[index]
        if area >= 12 and x+w > 18 and x < 46 and y+h > 10:
            cleaned[labels == index] = 1
    if cleaned.sum() < 80:
        return None
    ys,xs = np.where(cleaned)
    x0,x1,y0,y1 = xs.min(),xs.max()+1,ys.min(),ys.max()+1
    silhouette = cv2.resize(cleaned[y0:y1,x0:x1].astype(float),(40,40), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(cell, cv2.COLOR_BGR2GRAY).astype(float)/255
    ink = cv2.resize((gray*cleaned)[y0:y1,x0:x1],(40,40), interpolation=cv2.INTER_AREA)
    return np.concatenate((silhouette.ravel()*.7, ink.ravel()*.7)).astype(np.float32)


def placement(symbols, orientation):
    board = chess.Board(None)
    for index, symbol in enumerate(symbols):
        if symbol:
            row,col = divmod(index,8)
            square = chess.square(col,7-row) if orientation == "white" else chess.square(7-col,row)
            board.set_piece_at(square, chess.Piece.from_symbol(symbol))
    return board.board_fen()


def screen_square(index, orientation):
    row, col = divmod(index, 8)
    return chess.square(col, 7-row) if orientation == "white" else chess.square(7-col, row)


def _rank_digit(cell, ink_color, background):
    """Read just the 1/8 rank glyph from its reserved corner, without full OCR."""
    patch = cell[1:22, :12]
    direction = ink_color-background
    pixels = patch.astype(float)-background
    projection = np.sum(pixels*direction,axis=2)/max(1,float(np.sum(direction*direction)))
    residual = np.linalg.norm(pixels-projection[:,:,None]*direction,axis=2)
    mask = ((projection > .24) & (residual < 55)).astype(np.uint8)*255
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    components = [i for i in range(1, count) if stats[i,4] >= 5 and stats[i,3] >= 6]
    if not components:
        return None
    index = max(components, key=lambda i: stats[i,4])
    x,y,w,h,_ = stats[index]
    glyph = (labels[y:y+h,x:x+w] == index).astype(np.uint8)*255
    ratio = w/h
    _, hierarchy = cv2.findContours(glyph, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    holes = sum(item[3] != -1 for item in hierarchy[0]) if hierarchy is not None else 0
    if ratio < .48 and holes == 0:
        return 1
    if .48 <= ratio < .95 and holes >= 1:
        return 8
    return None


def detect_orientation(image, rect, cells, symbols, previous=None):
    samples = grid_samples(image, rect)
    parity = np.array([(r+c)%2 for r in range(8) for c in range(8)])
    colors = [np.median(samples[parity == k], axis=0) for k in (0,1)]
    top = _rank_digit(cells[0], colors[1], colors[0])
    bottom = _rank_digit(cells[56], colors[0], colors[1])
    votes = []
    if top in (1,8):
        votes.append("white" if top == 8 else "black")
    if bottom in (1,8):
        votes.append("white" if bottom == 1 else "black")
    if votes and len(set(votes)) == 1:
        return votes[0]
    for orientation in ("white", "black"):
        if placement(symbols, orientation) == chess.Board().board_fen():
            return orientation
    if previous:
        return previous
    # A highlighted pawn move has a direction and can resolve a hidden label.
    choices = [orientation for orientation in ("white", "black")
               if highlighted_move(image, rect, symbols, orientation)[0] is not None]
    if len(choices) == 1:
        return choices[0]
    return None


def highlighted_move(image, rect, symbols, orientation):
    samples = grid_samples(image, rect)
    parity = np.array([(r+c)%2 for r in range(8) for c in range(8)])
    centers = [np.median(samples[parity == k], axis=0) for k in (0,1)]
    differences = samples-np.array(centers)[parity]
    # Chess.com's yellow/green fill lowers blue at both ends of the move.
    # Compression around white pieces can brighten red/green too, but does
    # not lower blue; do not count those edges as extra highlighted squares.
    highlighted = [i for i,d in enumerate(differences)
                   if np.linalg.norm(d) > 32 and (d[1] > 16 or d[2] > 16 or (d[0] < -30 and min(d[1:]) > -5)) and d[0] < -8]
    if len(highlighted) != 2:
        return None, None
    occupied = [i for i in highlighted if symbols[i]]
    if len(occupied) != 1:
        return None, None
    destination = occupied[0]
    origin = next(i for i in highlighted if i != destination)
    source, target = screen_square(origin, orientation), screen_square(destination, orientation)
    piece = chess.Piece.from_symbol(symbols[destination])
    dx = chess.square_file(target)-chess.square_file(source)
    dy = chess.square_rank(target)-chess.square_rank(source)
    if piece.piece_type == chess.PAWN:
        forward = 1 if piece.color else -1
        plausible = (dy == forward and abs(dx) <= 1) or (dy == 2*forward and dx == 0)
    elif piece.piece_type == chess.KNIGHT:
        plausible = sorted((abs(dx),abs(dy))) == [1,2]
    elif piece.piece_type == chess.KING:
        plausible = max(abs(dx),abs(dy)) == 1 or (abs(dx) == 2 and dy == 0)
    elif piece.piece_type == chess.BISHOP:
        plausible = abs(dx) == abs(dy)
    elif piece.piece_type == chess.ROOK:
        plausible = dx == 0 or dy == 0
    else:
        plausible = dx == 0 or dy == 0 or abs(dx) == abs(dy)
    if not plausible:
        return None, None
    return ("black" if piece.color else "white"), (source, target)


class Recognizer:
    def __init__(self, root):
        self.templates = {}
        for symbol in SYMBOLS:
            name = ("w" if symbol.isupper() else "b") + symbol.lower()
            rgba = cv2.imread(str(Path(root)/"assets"/"pieces"/"neo"/f"{name}.png"), cv2.IMREAD_UNCHANGED)
            if rgba is None:
                raise RuntimeError("Piece references missing. Run setup_app.py first.")
            rgba = cv2.resize(rgba,(64,64),interpolation=cv2.INTER_AREA)
            alpha = rgba[:,:,3:4].astype(float)/255
            features = []
            for bg in ((238,238,210),(118,150,86),(180,180,180)):
                composite = (rgba[:,:,:3]*alpha+np.array(bg[::-1])*(1-alpha)).astype(np.uint8)
                features.append(feature(composite))
            self.templates[symbol] = features
        self.custom = False
        self._rebuild()

    def _rebuild(self):
        self._previous = None
        self.labels = [symbol for symbol, values in self.templates.items() for v in values if v is not None]
        self.matrix = np.stack([v for values in self.templates.values() for v in values if v is not None])

    def learn(self, cells, orientation, fen=chess.STARTING_FEN):
        board = chess.Board(fen)
        learned = {}
        for index, cell in enumerate(cells):
            row,col = divmod(index,8)
            square = chess.square(col,7-row) if orientation == "white" else chess.square(7-col,row)
            piece = board.piece_at(square)
            vector = feature(cell)
            if piece and vector is None:
                raise ValueError("Some expected pieces are missing. Show the starting position, then learn again.")
            if not piece and vector is not None:
                raise ValueError("The board is not in the starting position. Reset the displayed game first.")
            if piece:
                learned.setdefault(piece.symbol(),[]).append(vector)
        self.templates.update(learned)
        self.custom = True
        self._rebuild()

    def _classify(self, cell):
        vector = feature(cell)
        if vector is None:
            return None, 0.
        errors = np.mean((self.matrix-vector)**2,axis=1)
        best = int(np.argmin(errors))
        return self.labels[best], float(errors[best])

    def read(self, cells):
        # A move changes only a few squares; reuse the result for identical ones.
        previous = self._previous
        results = [previous[1][index] if previous and np.array_equal(cell, previous[0][index])
                   else self._classify(cell) for index, cell in enumerate(cells)]
        self._previous = (cells, results)
        symbols = [symbol for symbol, _ in results]
        confidences = [max(0.,1-error*8) for symbol, error in results if symbol]
        uncertain = [index for index, (symbol, error) in enumerate(results) if symbol and error > .055]
        return symbols, (min(confidences) if confidences else 0), uncertain
