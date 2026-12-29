"""Path selection for DATA spread over several paths.

The path rotation follows the C-model: a path carries BYTES_PER_PATH, then the
selector moves on to the next path number.
"""


class PathSelector:
    def __init__(self, paths=1, bytes_per_path=4096):
        if type(paths) is not int or not 1 <= paths <= 1023:
            raise ValueError("PATHS must be 1 to 1023")
        if type(bytes_per_path) is not int or bytes_per_path < 1:
            raise ValueError("BYTES_PER_PATH must be positive")
        self.paths, self.bytes_per_path = paths, bytes_per_path
        self.current = self.bytes = 0
        self.sent = [0] * paths

    def pick(self, size):
        """Path for the next DATA packet."""
        if self.bytes >= self.bytes_per_path:
            self.current = (self.current + 1) % self.paths
            self.bytes = 0
        self.bytes += size
        self.sent[self.current] += 1
        return self.current
