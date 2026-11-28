FROM alpine:3.23 AS build
RUN apk add --no-cache asterisk-dev build-base autoconf automake libtool git alsa-lib-dev sqlite-dev
RUN git clone https://github.com/biaide/asterisk-chan-quectel.git /src
WORKDIR /src
RUN git checkout 005f74f11a8bac5102e17a6d092136f20336f4db && ./bootstrap && ./configure --with-astversion=$(asterisk -V | awk '{print $2}') --with-asterisk=/usr/include DESTDIR=/usr/lib/asterisk/modules && make -j2
FROM alpine:3.23
RUN apk add --no-cache asterisk asterisk-sounds-en alsa-lib alsa-utils sqlite-libs && mkdir -p /run/asterisk /var/lib/asterisk /var/log/asterisk /var/spool/asterisk
COPY --from=build /src/chan_quectel.so /usr/lib/asterisk/modules/chan_quectel.so
CMD ["asterisk","-f","-vv"]
