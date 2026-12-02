# KurdPDF in a container: the local web page by default, the whole CLI otherwise.
#   docker run --rm -p 127.0.0.1:8765:8765 -v kurdpdf-data:/data ghcr.io/kanilabs/kurdpdf
#   docker run --rm -v "$PWD:/work" ghcr.io/kanilabs/kurdpdf book.pdf --format txt,docx

FROM python:3.14-slim-trixie AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/kurdpdf UV_PYTHON_DOWNLOADS=never
WORKDIR /src
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.14-slim-trixie
LABEL org.opencontainers.image.title="KurdPDF" \
      org.opencontainers.image.description="Correct Central Kurdish (Sorani) text from PDFs: TXT, DOCX, ODT, Markdown, EPUB, LaTeX, JSON" \
      org.opencontainers.image.source="https://github.com/kanilabs/kurdpdf" \
      org.opencontainers.image.documentation="https://kanilabs.github.io/kurdpdf/" \
      org.opencontainers.image.licenses="GPL-3.0-or-later"
# Tesseract with the Arabic and Persian models; a Central Kurdish model goes in /data/tessdata.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-ara tesseract-ocr-fas fontconfig fonts-vazirmatn \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 kurdpdf \
    && mkdir -p /data /work && chown kurdpdf:kurdpdf /data /work
COPY --from=build /opt/kurdpdf /opt/kurdpdf
ENV PATH=/opt/kurdpdf/bin:$PATH XDG_DATA_HOME=/data XDG_CONFIG_HOME=/data/config PYTHONUNBUFFERED=1
USER kurdpdf
WORKDIR /work
VOLUME ["/data"]
EXPOSE 8765
ENTRYPOINT ["kurdpdf"]
CMD ["web", "--host", "0.0.0.0", "--port", "8765", "--no-browser", "--keep-token"]
