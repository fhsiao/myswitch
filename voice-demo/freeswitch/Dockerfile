# freeswitch:demo = your freeswitch:local + mod_audio_stream + the demo dialplan.
# FreeSWITCH itself is not rebuilt. demo.sh puts the inputs in place:
#   debs/libfreeswitch-dev_*.deb    headers from your own FreeSWITCH build
#   src/mod_audio_stream/           module source, pinned commit
ARG BASE=freeswitch:local

# ---- stage 1: compile the module --------------------------------------------
FROM ${BASE} AS build
USER root
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      build-essential cmake pkg-config libevent-dev libspeexdsp-dev libssl-dev zlib1g-dev
COPY debs/ /tmp/debs/
RUN apt-get install -y --no-install-recommends /tmp/debs/libfreeswitch-dev_*.deb
COPY src/mod_audio_stream/ /src/
RUN cmake -S /src -B /build -DCMAKE_BUILD_TYPE=Release \
 && cmake --build /build -j"$(nproc)" \
 && mkdir -p /out \
 && cp /build/mod_audio_stream.so /out/ \
 && pkg-config --variable=modulesdir freeswitch > /out/modulesdir

# ---- stage 2: your image plus the module ------------------------------------
FROM ${BASE}
USER root
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      libevent-2.1-7t64 libevent-pthreads-2.1-7t64 libspeexdsp1 zlib1g \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /out/ /tmp/out/
# Install the module, and stop the build if any library it needs is missing.
RUN set -eu; dir="$(cat /tmp/out/modulesdir)"; test -f "$dir/mod_sofia.so"; \
    install -m 0644 /tmp/out/mod_audio_stream.so "$dir/"; rm -rf /tmp/out; \
    ldd "$dir/mod_audio_stream.so"; \
    if ldd "$dir/mod_audio_stream.so" | grep "not found"; then exit 1; fi

COPY conf/01_demo.xml /etc/freeswitch/dialplan/public/01_demo.xml
# Changes to the stock (vanilla) config:
#  - no STUN lookup: use the container's own address in SIP and SDP
#  - load mod_audio_stream
#  - event socket on localhost only (fs_cli inside the container still works)
#  - drop the sample gateway and the IPv6 profiles
RUN set -eu; cd /etc/freeswitch; \
    sed -i -E 's#cmd="stun-set" data="external_(rtp|sip)_ip=[^"]*"#cmd="set" data="external_\1_ip=$${local_ip_v4}"#' vars.xml; \
    grep -c 'external_[a-z]*_ip=$${local_ip_v4}"' vars.xml | grep -qx 2; \
    sed -i 's#^</include>#  <X-PRE-PROCESS cmd="env-set" data="demo_ws_url=$DEMO_WS_URL"/>\n</include>#' vars.xml; \
    grep -q demo_ws_url vars.xml; \
    sed -i 's#</modules>#  <load module="mod_audio_stream"/>\n  </modules>#' autoload_configs/modules.conf.xml; \
    grep -q mod_audio_stream autoload_configs/modules.conf.xml; \
    sed -i -E 's#(name="listen-ip" value=")[^"]*#\1127.0.0.1#' autoload_configs/event_socket.conf.xml; \
    rm -f sip_profiles/external/example.xml directory/default/example.com.xml; \
    rm -rf sip_profiles/*-ipv6*
ENV DEMO_WS_URL=ws://127.0.0.1:8765/
