# The build helper verifies this local base's immutable image ID before and after
# building. Runtime configuration always uses the resulting full sha256 ID.
FROM mac-attachment-doc:20261028
LABEL org.mac-workbench.purpose="isolated-engineering" org.mac-workbench.codex="0.165.0" org.mac-workbench.node="22.20.0"
USER root
COPY codex/ /opt/codex/
COPY node/ /opt/node/
COPY provenance.json /opt/workbench-engineering/provenance.json
COPY runner.py /opt/workbench-engineering/runner.py
RUN chmod 755 /opt/codex/bin/* /opt/codex/codex-resources/bwrap /opt/codex/codex-path/rg /opt/node/bin/node && ln -s ../lib/node_modules/npm/bin/npm-cli.js /opt/node/bin/npm && ln -s ../lib/node_modules/npm/bin/npx-cli.js /opt/node/bin/npx && /opt/codex/bin/codex --version && /opt/node/bin/node --version && /usr/bin/python3 --version
ENV PATH="/opt/codex/bin:/opt/codex/codex-path:/opt/node/bin:/usr/local/bin:/usr/bin:/bin"
USER 10001:10001
WORKDIR /workspace
ENTRYPOINT ["/usr/bin/python3"]
