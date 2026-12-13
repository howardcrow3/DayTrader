"""Research lab: Claude proposes strategies, plain code here judges them.

Nothing in this package places orders. See lab/README.md.
"""

import os as _os

# Arrow's default allocator keeps freed memory for reuse, which on the 1 GB
# server costs ~70 MB more peak than the system allocator. Must be set before
# pyarrow is imported.
_os.environ.setdefault("ARROW_DEFAULT_MEMORY_POOL", "system")
