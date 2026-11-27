# Use the same locally verified Python base as evidence-parser.
ARG PYTHON_BASE
FROM ${PYTHON_BASE}
COPY worker.py /app/worker.py
USER 65532:65532
ENTRYPOINT ["python","-I","-B","/app/worker.py"]
