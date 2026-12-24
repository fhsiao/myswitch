# pjsua:demo = the pjsip command-line phone, compiled from source (tag 2.18).
# No sound card, video or TLS: it plays a WAV file into the call.
# demo.sh puts the source in src/pjproject.
ARG BASE=fcr.fmr.com/fmr-base/ubuntu:24

FROM ${BASE} AS build
USER root
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      build-essential python3 uuid-dev
COPY src/pjproject/ /src/
WORKDIR /src
RUN touch pjlib/include/pj/config_site.h \
 && ./configure --disable-sound --disable-video --disable-ssl --disable-opus \
      --disable-libwebrtc --disable-libwebrtc-aec3 --disable-libyuv --disable-openh264 \
 && make dep > /dev/null && make \
 && cp pjsip-apps/bin/pjsua-* /pjsua && strip /pjsua

FROM ${BASE}
USER root
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      libuuid1 && rm -rf /var/lib/apt/lists/*
COPY --from=build /pjsua /usr/local/bin/pjsua
COPY phone.sh /usr/local/bin/phone.sh
RUN chmod 755 /usr/local/bin/phone.sh; ldd /usr/local/bin/pjsua; \
    if ldd /usr/local/bin/pjsua | grep "not found"; then exit 1; fi
USER nobody
ENTRYPOINT ["/usr/local/bin/phone.sh"]
