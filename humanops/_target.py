"""The shared currency of the locator layer: a Target.

Every finder (UIA, OCR, template, contours, OmniParser) returns Targets,
and the action layer consumes them directly (for both coordinates and
bounding-box-aware click sampling).
"""

from dataclasses import asdict, dataclass


@dataclass
class Target:
    x: int
    y: int
    w: int
    h: int
    score: float = 1.0
    kind: str = "region"
    label: str = ""
    source: str = ""

    @property
    def center(self):
        return (int(self.x + self.w / 2), int(self.y + self.h / 2))

    def area(self):
        return max(0, self.w) * max(0, self.h)

    def contains(self, other, *, fraction=0.6):
        """True when *other* sits mostly (by default) inside this box."""
        ix = max(0, min(self.x + self.w, other.x + other.w) - max(self.x, other.x))
        iy = max(0, min(self.y + self.h, other.y + other.h) - max(self.y, other.y))
        inter = ix * iy
        return inter >= fraction * max(1, other.area())

    def iou(self, other):
        ix = max(0, min(self.x + self.w, other.x + other.w) - max(self.x, other.x))
        iy = max(0, min(self.y + self.h, other.y + other.h) - max(self.y, other.y))
        inter = ix * iy
        if inter <= 0:
            return 0.0
        union = self.area() + other.area() - inter
        return inter / max(1, union)

    def offset(self, dx, dy):
        return Target(self.x + dx, self.y + dy, self.w, self.h,
                      self.score, self.kind, self.label, self.source)

    def to_dict(self):
        return asdict(self)
