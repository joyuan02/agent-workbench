# Writer conversion keeps its existing image. This adds explicit Calc/Impress PDF filters.
# The build helper verifies this local tag against its immutable ID before/after build.
FROM mac-attachment-doc:20261028
USER root
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-calc libreoffice-impress && rm -rf /var/lib/apt/lists/*
USER 10001:10001
