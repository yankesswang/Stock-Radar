"""Container-only Qlib defaults for every generated-code/qrun subprocess."""
import os

if os.environ.get("RD_CPU_SANDBOX") == "1":
    import random
    import numpy as np
    import qlib

    random.seed(42)
    np.random.seed(42)
    if os.environ.get("RD_WORKFLOW_MODE") == "model":
        import torch
        torch.manual_seed(42)
        torch.set_num_threads(2)

    _original_init = qlib.init

    def _cpu_init(*args, **kwargs):
        kwargs.setdefault("provider_uri", "/input/provider")
        kwargs.setdefault("region", "us")
        kwargs["kernels"] = 1
        kwargs["joblib_backend"] = "threading"
        return _original_init(*args, **kwargs)

    qlib.init = _cpu_init
