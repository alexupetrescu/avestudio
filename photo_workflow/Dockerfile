FROM python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    WORKFLOW_HOST=0.0.0.0 WORKFLOW_PORT=8787 WORKFLOW_DATA=/data \
    WORKFLOW_INPUT=/input WORKFLOW_OUTPUT=/output WORKFLOW_MODELS=/opt/ave-models \
    WORKFLOW_CPU_THREADS=4 OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4
WORKDIR /app
COPY photo_workflow/requirements.txt /app/requirements.txt
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY photo_workflow/model_files.py /app/photo_workflow/model_files.py
RUN python -m photo_workflow.model_files /opt/ave-models
RUN groupadd --gid 1000 workflow && useradd --uid 1000 --gid 1000 --no-create-home workflow \
    && mkdir /data /output /input /models && chown workflow:workflow /data /output /input /models
COPY --chown=workflow:workflow photo_workflow /app/photo_workflow
COPY static/admin/css/ave-theme.css /app/static/admin/css/ave-theme.css
USER workflow
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/api/state', timeout=3).read()"
CMD ["python", "-m", "photo_workflow.server"]
