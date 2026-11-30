FROM python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2
ARG TORCH_FLAVOR=cpu
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    WORKFLOW_HOST=0.0.0.0 WORKFLOW_PORT=8787 WORKFLOW_DATA=/data \
    WORKFLOW_INPUT=/input WORKFLOW_OUTPUT=/output TORCH_HOME=/models \
    WORKFLOW_CPU_THREADS=4 OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4
WORKDIR /app
COPY photo_workflow/requirements.txt /app/requirements.txt
RUN python -m pip install --no-cache-dir -r requirements.txt
RUN python -m pip install --no-cache-dir \
    --index-url https://download.pytorch.org/whl/${TORCH_FLAVOR} \
    torch==2.14.0+${TORCH_FLAVOR} torchvision==0.29.1+${TORCH_FLAVOR}
# Use the project's unchanged facenet runtime. Install its dependencies explicitly
# above so the CPU-specific wheel metadata does not replace a CUDA installation.
COPY ops/vendor/facenet_pytorch-2.6.0+avestudio1-py3-none-any.whl /tmp/facenet.whl
RUN mv /tmp/facenet.whl /tmp/facenet_pytorch-2.6.0+avestudio1-py3-none-any.whl \
    && python -m pip install --no-cache-dir --no-deps /tmp/facenet_pytorch-2.6.0+avestudio1-py3-none-any.whl \
    && rm /tmp/facenet_pytorch-2.6.0+avestudio1-py3-none-any.whl
RUN groupadd --gid 1000 workflow && useradd --uid 1000 --gid 1000 --no-create-home workflow \
    && mkdir /data /output /input /models && chown workflow:workflow /data /output /input /models
COPY --chown=workflow:workflow photo_workflow /app/photo_workflow
USER workflow
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/api/state', timeout=3).read()"
CMD ["python", "-m", "photo_workflow.server"]
