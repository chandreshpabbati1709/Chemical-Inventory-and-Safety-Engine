"""Hand-written data structures used by the inventory engine.

Stack      - undo of mistaken entries            (LIFO)
Queue      - manager's alert notifications       (FIFO, linked list)
MinHeap    - which chemical is closest to empty  (priority, with update-key)
"""


# ------------------------------------------------------------------ Stack
class Stack:
    """LIFO. push / pop / peek are all O(1)."""

    def __init__(self):
        self._items = []

    def push(self, item):
        self._items.append(item)

    def pop(self):
        if not self._items:
            raise IndexError("pop from empty stack")
        return self._items.pop()

    def peek(self):
        if not self._items:
            raise IndexError("peek at empty stack")
        return self._items[-1]

    def is_empty(self):
        return not self._items

    def __len__(self):
        return len(self._items)


# ------------------------------------------------------------------ Queue
class _Node:
    __slots__ = ("value", "next")

    def __init__(self, value):
        self.value = value
        self.next = None


class Queue:
    """FIFO built on a singly linked list. enqueue / dequeue are O(1)."""

    def __init__(self):
        self._head = None      # dequeue from here
        self._tail = None      # enqueue here
        self._size = 0

    def enqueue(self, value):
        node = _Node(value)
        if self._tail is None:
            self._head = self._tail = node
        else:
            self._tail.next = node
            self._tail = node
        self._size += 1

    def dequeue(self):
        if self._head is None:
            raise IndexError("dequeue from empty queue")
        node = self._head
        self._head = node.next
        if self._head is None:
            self._tail = None
        self._size -= 1
        return node.value

    def peek(self):
        if self._head is None:
            raise IndexError("peek at empty queue")
        return self._head.value

    def to_list(self):
        out, node = [], self._head
        while node:
            out.append(node.value)
            node = node.next
        return out

    def __len__(self):
        return self._size


# ---------------------------------------------------------------- MinHeap
class MinHeap:
    """Binary min-heap of (item_id, key); smallest key at the root.

    A position map (item_id -> index) lets us change one item's key in O(log n)
    without leaving stale entries behind.

        push, pop, update : O(log n)       peek : O(1)
    """

    def __init__(self):
        self._a = []           # list of [item_id, key]
        self._pos = {}         # item_id -> index in self._a

    def __len__(self):
        return len(self._a)

    def __contains__(self, item_id):
        return item_id in self._pos

    def peek(self):
        if not self._a:
            raise IndexError("peek at empty heap")
        return tuple(self._a[0])

    def push(self, item_id, key):
        if item_id in self._pos:
            raise ValueError(f"{item_id} already in heap; use update()")
        self._a.append([item_id, key])
        self._pos[item_id] = len(self._a) - 1
        self._sift_up(len(self._a) - 1)

    def pop(self):
        if not self._a:
            raise IndexError("pop from empty heap")
        self._swap(0, len(self._a) - 1)
        item_id, key = self._a.pop()
        del self._pos[item_id]
        if self._a:
            self._sift_down(0)
        return item_id, key

    def update(self, item_id, new_key):
        i = self._pos[item_id]
        self._a[i][1] = new_key
        self._sift_up(i)
        self._sift_down(self._pos[item_id])

    def copy(self):
        h = MinHeap()
        h._a = [list(x) for x in self._a]
        h._pos = dict(self._pos)
        return h

    # --- internals ---
    def _swap(self, i, j):
        self._a[i], self._a[j] = self._a[j], self._a[i]
        self._pos[self._a[i][0]] = i
        self._pos[self._a[j][0]] = j

    def _sift_up(self, i):
        while i > 0:
            parent = (i - 1) // 2
            if self._a[i][1] < self._a[parent][1]:
                self._swap(i, parent)
                i = parent
            else:
                break

    def _sift_down(self, i):
        n = len(self._a)
        while True:
            left, right, smallest = 2 * i + 1, 2 * i + 2, i
            if left < n and self._a[left][1] < self._a[smallest][1]:
                smallest = left
            if right < n and self._a[right][1] < self._a[smallest][1]:
                smallest = right
            if smallest == i:
                break
            self._swap(i, smallest)
            i = smallest


# ------------------------------------------------------------------ Graph
class Graph:
    """Undirected graph stored as an ADJACENCY LIST: node -> {neighbour: reason}.

    Used for chemical incompatibility: an edge means "do not use / store together".
        add_edge, are_adjacent : O(1)       conflicts(k nodes) : O(k^2)
        greedy_coloring        : O(V log V + E)
    """

    def __init__(self):
        self._adj = {}

    def add_node(self, node):
        self._adj.setdefault(node, {})

    def add_edge(self, a, b, reason=""):
        if a == b:
            raise ValueError("a chemical cannot conflict with itself")
        self._adj.setdefault(a, {})[b] = reason
        self._adj.setdefault(b, {})[a] = reason

    def are_adjacent(self, a, b):
        return b in self._adj.get(a, {})

    def reason(self, a, b):
        return self._adj.get(a, {}).get(b, "")

    def neighbours(self, node):
        return sorted(self._adj.get(node, {}))

    def degree(self, node):
        return len(self._adj.get(node, {}))

    def nodes(self):
        return sorted(self._adj)

    def edges(self):
        """Every edge once, as (a, b, reason) with a < b."""
        return [(a, b, why) for a in sorted(self._adj)
                for b, why in sorted(self._adj[a].items()) if a < b]

    def conflicts(self, nodes):
        """Check every PAIR among the given nodes: O(k^2) edge lookups of O(1) each."""
        nodes = list(dict.fromkeys(nodes))                 # remove duplicates, keep order
        found = []
        for i in range(len(nodes)):
            for j in range(i + 1, len(nodes)):
                if self.are_adjacent(nodes[i], nodes[j]):
                    found.append((nodes[i], nodes[j], self.reason(nodes[i], nodes[j])))
        return found

    def greedy_coloring(self):
        """Welsh-Powell greedy colouring: give each node the smallest 'shelf number' not used
        by a neighbour, handling high-degree nodes first. No two adjacent nodes share a colour."""
        order = sorted(self._adj, key=lambda n: (-self.degree(n), n))
        colour = {}
        for n in order:
            used = {colour[m] for m in self._adj[n] if m in colour}
            c = 0
            while c in used:
                c += 1
            colour[n] = c
        return colour


# ------------------------------------------------------------------- Trie
class _TrieNode:
    __slots__ = ("children", "ids")

    def __init__(self):
        self.children = {}          # char -> _TrieNode
        self.ids = set()            # items whose token ends exactly at this node


class Trie:
    """Prefix tree. insert: O(L).  starts_with: O(L + size of the matching subtree),
    where L is the length of the typed prefix - independent of how many words are stored."""

    def __init__(self):
        self.root = _TrieNode()

    def insert(self, word, item_id):
        node = self.root
        for ch in word:
            node = node.children.setdefault(ch, _TrieNode())
        node.ids.add(item_id)

    def starts_with(self, prefix):
        node = self.root
        for ch in prefix:
            node = node.children.get(ch)
            if node is None:
                return set()
        found, stack = set(), [node]
        while stack:                                       # collect the whole subtree
            n = stack.pop()
            found |= n.ids
            stack.extend(n.children.values())
        return found


# --------------------------------------------------------------- AVL tree
class _AVLNode:
    __slots__ = ("key", "value", "left", "right", "height")

    def __init__(self, key, value):
        self.key, self.value = key, value
        self.left = self.right = None
        self.height = 1


class AVLTree:
    """Self-balancing binary search tree (keys must be comparable, e.g. tuples).

        insert, delete, find : O(log n) guaranteed     (height stays <= ~1.44 log2 n)
        inorder              : O(n), already sorted
        range(lo, hi)        : O(log n + m) for m results

    After every insert/delete we walk back up and fix any node whose two sides differ in
    height by more than 1, using the four rotations: LL, RR, LR, RL.
    """

    def __init__(self):
        self.root = None
        self._size = 0

    def __len__(self):
        return self._size

    # ---------- public ----------
    def insert(self, key, value=None):
        self.root = self._insert(self.root, key, value)

    def delete(self, key):
        self.root = self._delete(self.root, key)

    def find(self, key):
        n = self.root
        while n:
            if key == n.key:
                return n.value
            n = n.left if key < n.key else n.right
        return None

    def inorder(self):
        out = []
        self._inorder(self.root, out)
        return out

    def range(self, lo, hi):
        out = []
        self._range(self.root, lo, hi, out)
        return out

    def height(self):
        return self._h(self.root)

    def is_balanced(self):
        """True if every node has correct stored height and |balance| <= 1 (used in tests)."""
        def check(n):
            if n is None:
                return 0
            lh, rh = check(n.left), check(n.right)
            if lh < 0 or rh < 0 or abs(lh - rh) > 1 or n.height != 1 + max(lh, rh):
                return -1
            return n.height
        return check(self.root) >= 0

    # ---------- helpers ----------
    @staticmethod
    def _h(n):
        return n.height if n else 0

    def _balance(self, n):
        return self._h(n.left) - self._h(n.right) if n else 0

    def _update(self, n):
        n.height = 1 + max(self._h(n.left), self._h(n.right))

    def _rot_right(self, y):             #     y            x
        x = y.left                       #    /            / \
        y.left, x.right = x.right, y     #   x     ->     a   y
        self._update(y)
        self._update(x)
        return x

    def _rot_left(self, x):              #   x                y
        y = x.right                      #    \              / \
        x.right, y.left = y.left, x      #     y     ->     x   c
        self._update(x)
        self._update(y)
        return y

    def _rebalance(self, n):
        self._update(n)
        bal = self._balance(n)
        if bal > 1:                                       # left side too tall
            if self._balance(n.left) < 0:                 # LR case
                n.left = self._rot_left(n.left)
            return self._rot_right(n)                     # LL case
        if bal < -1:                                      # right side too tall
            if self._balance(n.right) > 0:                # RL case
                n.right = self._rot_right(n.right)
            return self._rot_left(n)                      # RR case
        return n

    def _insert(self, n, key, value):
        if n is None:
            self._size += 1
            return _AVLNode(key, value)
        if key == n.key:
            n.value = value                               # same key: replace value
            return n
        if key < n.key:
            n.left = self._insert(n.left, key, value)
        else:
            n.right = self._insert(n.right, key, value)
        return self._rebalance(n)

    def _delete(self, n, key):
        if n is None:
            return None                                   # key not present: nothing to do
        if key < n.key:
            n.left = self._delete(n.left, key)
        elif key > n.key:
            n.right = self._delete(n.right, key)
        else:
            if n.left is None or n.right is None:         # 0 or 1 child
                self._size -= 1
                return n.left or n.right
            succ = n.right                                # 2 children: use in-order successor
            while succ.left:
                succ = succ.left
            n.key, n.value = succ.key, succ.value        # copy successor up, then remove it below
            n.right = self._delete(n.right, succ.key)
        return self._rebalance(n)

    def _inorder(self, n, out):
        if n:
            self._inorder(n.left, out)
            out.append((n.key, n.value))
            self._inorder(n.right, out)

    def _range(self, n, lo, hi, out):
        if n is None:
            return
        if lo < n.key:
            self._range(n.left, lo, hi, out)
        if lo <= n.key <= hi:
            out.append((n.key, n.value))
        if n.key < hi:
            self._range(n.right, lo, hi, out)
