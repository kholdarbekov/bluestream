"""The generic customer-notice module must not pull the reorder engine's messaging module into its import graph.

customer_notices is shared by every notice; it takes one outcome string from the reorder package. That string
lives in the leaf event writer, so importing customer_notices in a fresh process leaves messaging unloaded.
"""

import subprocess
import sys

_PROBE = (
    "import sys\n"
    "import business_app.services.customer_notices\n"
    "print('reorder_reminders.messaging' in ' '.join(sys.modules))\n"
)


def test_customer_notices_does_not_load_the_reorder_messaging_module():
    result = subprocess.run([sys.executable, "-c", _PROBE], capture_output=True, text=True, check=True)

    assert result.stdout.strip() == "False"
