"""Private local verifier process for a single closed product, with no T3 authority."""

import json
import sys
from pathlib import Path

import grader

if __name__ == "__main__":
    store, artifact, order, plan, key = sys.argv[1:]
    print(json.dumps(grader.grade(Path(store), artifact, order, Path(key), plan)))
