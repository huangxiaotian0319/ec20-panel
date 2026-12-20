#!/bin/sh
# Build a router-ready archive from the checked-out commit, never from local .env or site/ data.
set -eu
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
bundle="$work/bundle"
mkdir "$bundle"
git archive --format=tar --output="$work/source.tar" HEAD -- \
  .env.example compose.yaml Dockerfile Dockerfile.panel LICENSE NOTICE.md README.md CHANGELOG.md docs/API.md \
  backend ':!backend/dev_server.py' config watchdog web \
  deploy/install.sh deploy/update.sh deploy/update-ui.sh deploy/push.sh deploy/selftest.sh deploy/verify.py \
  deploy/nginx.conf deploy/panel-public.compose.yaml
tar -xf "$work/source.tar" -C "$bundle"
mv "$bundle/web" "$work/web"
version=$(cd "$work/web" && node -p "require('./package.json').version")
if ! printf '%s\n' "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' ||
   [ "${1:-$version}" != "$version" ] ||
   [ "$(awk '/^## / {print $2;exit}' "$bundle/CHANGELOG.md")" != "$version" ] ||
   ! grep -Fxq "VERSION = '$version'" "$bundle/backend/panelapi.py"; then
  echo 'Release tag, changelog, frontend and backend versions must agree' >&2
  exit 1
fi

mkdir "$bundle/web"
(
  cd "$work/web"
  npm ci --no-audit --no-fund
  npm run build
  cp LICENSE "$bundle/web/"
  node > "$bundle/web/THIRD_PARTY_NOTICES.txt" <<'JS'
const fs = require('node:fs')
for (const [dir, pkg] of Object.entries(require('./package-lock.json').packages)) {
  if (!dir || pkg.dev || !fs.existsSync(dir)) continue
  const license = fs.readdirSync(dir).find(f => /^licen[cs]e(\.\w+)?$/i.test(f))
  console.log(`${dir.split('node_modules/').pop()} ${pkg.version} (${pkg.license})`)
  if (license) console.log(fs.readFileSync(`${dir}/${license}`, 'utf8'))
  console.log()
}
JS
)
mv "$work/web/dist" "$bundle/www"
test -s "$bundle/www/index.html"
name="ec20-panel-$version"
mv "$bundle" "$work/$name"
mkdir -p dist
# A root extraction on OpenWrt must not assign files to the build machine's user.
case "$(tar --version)" in
  *bsdtar*) set -- --uid 0 --gid 0 --uname root --gname root ;;
  *) set -- --owner=0 --group=0 --numeric-owner ;;
esac
COPYFILE_DISABLE=1 tar --no-xattrs "$@" -czf "dist/$name.tar.gz" -C "$work" "$name"
echo "dist/$name.tar.gz"
