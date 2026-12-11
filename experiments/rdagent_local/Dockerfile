FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2
RUN apt-get update && apt-get install -y --no-install-recommends build-essential git curl libgomp1 coreutils \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy==2.2.6 pandas==2.3.3 torch==2.8.0 rdagent==1.0.0 mlflow==3.12.0 cython setuptools-scm
# PyPI 0.9.7 has no Linux ARM distribution. Build the exact official v0.9.7
# source rather than substituting a different version or x86 CUDA image.
RUN pip install --no-cache-dir --no-build-isolation git+https://github.com/microsoft/qlib.git@da920b7f954f48ab1bb64117c976710de198373e
RUN pip install --no-cache-dir h5py==3.15.1
ENV PYTHONPATH=/opt/experiment RD_CPU_SANDBOX=1
WORKDIR /run
ENTRYPOINT ["python", "/opt/experiment/run_workflow.py"]
COPY local_backend.py run_workflow.py sitecustomize.py /opt/experiment/
