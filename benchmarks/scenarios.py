# (profile, events per batch, simultaneous independent batches)
CASES = (
    ("quiet", 12000, 1),
    ("quiet", 60000, 1),
    ("quiet", 120000, 1),
    ("quiet", 240000, 1),
    ("quiet", 480000, 1),
    ("alert", 12000, 1),
    ("alert", 60000, 1),
    ("alert", 120000, 1),
    ("dense", 120000, 1),
    ("quiet", 60000, 2),
    ("quiet", 60000, 4),
)
