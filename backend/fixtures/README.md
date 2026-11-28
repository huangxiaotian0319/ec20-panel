CLI output samples for tests and the local dev server.

- device-state.txt, devices.txt, endpoints-idle.txt, channels-idle.txt, version.txt, uptime.txt:
  captured from the live router (Asterisk 20.15.2 + chan_quectel); IMEI, IMSI and SMSC replaced with fake digits.
- endpoints-registered.txt, channels-concise-call.txt: synthetic, written to Asterisk's documented column
  layout because no SIP client was registered and no call was active at capture time.
