#!/usr/bin/env python3
"""Stand-in for the DroidRun CLI so the API can be tested without a phone.

Behaviour is driven by env vars: FAKE_SLEEP (seconds) and FAKE_EXIT_CODE.
"""

import os
import sys
import time

print("fake mobilerun invoked with:", sys.argv[1:], flush=True)
time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
print("goal:", sys.argv[2] if len(sys.argv) > 2 else "", flush=True)
sys.exit(int(os.environ.get("FAKE_EXIT_CODE", "0")))
