# Licensing and notices

This repository has two parts under different terms.

| Path | License |
|---|---|
| `web/` (the web UI) | PolyForm Noncommercial License 1.0.0 — see `web/LICENSE` |
| everything else (`backend/`, `deploy/`, `watchdog/`, `config/`, `docs/`, Dockerfiles, compose file) | MIT — see `LICENSE` |

Because the web UI may only be used for noncommercial purposes, the gateway **as a whole, with this UI,
is for noncommercial use**. The backend and the deployment scripts can be reused under MIT on their own.

## web/ — derived from VoHive

The web UI is a derived work of the open-source project **VoHive** (https://github.com/6mb/vohive):
its layout shell, design tokens (CSS custom properties, glass surfaces, card styles) and several Vue
components were adapted from it. VoHive is licensed under the PolyForm Noncommercial License 1.0.0
(https://polyformproject.org/licenses/noncommercial/1.0.0). `web/LICENSE` is an unmodified copy of
VoHive's license file. As those terms require, the licensor's notice is passed on:

Required Notice: Copyright iniwex5 (https://github.com/iniwex5/vohive)

The changes and additions made for this project in `web/` are Copyright (c) 2026 huangxiaotian0319 and
are offered under the same PolyForm Noncommercial License 1.0.0.

## Components that are not in this repository

They are downloaded when the container images are built, and keep their own licenses:

- Asterisk (GPL-2.0), from the Alpine Linux package.
- chan_quectel, built from https://github.com/biaide/asterisk-chan-quectel at a pinned commit (GPL-2.0).
- lpac, the eUICC LPA used for eSIM management (AGPL-3.0), from the Alpine Linux package. The panel runs
  it as a separate command-line program.
- nginx (BSD-2-Clause), official image.
- The npm packages listed in `web/package.json` (Vue, Element Plus, Tailwind CSS, Vite and others, under
  their respective licenses) are installed when the UI is built.

The backend talks to Asterisk only through its command line, manager interface and AGI, as a separate
program.
