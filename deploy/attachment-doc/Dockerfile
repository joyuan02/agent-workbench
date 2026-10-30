# Reviewed Debian trixie base; overrides must also use a reviewed immutable digest.
ARG BASE_IMAGE=debian@sha256:62bd423aeee912639ca8ee681c2b762cb3e25137e0a92b20be455898a9f034ad
FROM ${BASE_IMAGE}
COPY install-packages.sh /opt/mac-convert/install-packages.sh
RUN /bin/sh /opt/mac-convert/install-packages.sh \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin converter
COPY convert.py /opt/mac-convert/convert.py
USER 10001:10001
ENV HOME=/tmp SAL_USE_VCLPLUGIN=svp
ENTRYPOINT ["/usr/bin/timeout", "--signal=KILL", "95s", "/usr/bin/python3", "/opt/mac-convert/convert.py"]
