#!/usr/bin/env bash
# Install or update the lab on the blackumber server (Ubuntu). Run as root:
#   sudo LAB_S3_BUCKET=<bucket from aws-setup.sh> bash install-lab.sh
# Safe to run again. The dashboard at /opt/daytrader is not touched.
#
# What it sets up:
#   /opt/lab            a checkout of the DayTrader repo on $LAB_BRANCH
#   /opt/lab/.env       Alpaca + SEC settings copied from /opt/daytrader/.env, plus the bucket
#   lab-nightly.timer   Tue-Sat 10:15 UTC: pull the branch, then `python -m lab nightly`
#                       (first run downloads ~10 years of history; later runs take minutes)
#   lake-news.timer     hourly: copy the dashboard's new headlines to s3://<bucket>/lake/ (read-only on its db)
#   lake-nightly.timer  Tue-Sat 11:30 UTC: `python -m lake nightly` (first run backfills bars and SEC tickers, hours)
set -euo pipefail

REPO="${LAB_REPO:-https://github.com/howardcrow3/DayTrader.git}"
BRANCH="${LAB_BRANCH:-lab/proposals}"
BUCKET="${LAB_S3_BUCKET:-}"
HERE="$(cd "$(dirname "$0")" && pwd)"

apt-get install -y -q git python3-venv >/dev/null
id daytrader >/dev/null 2>&1 || useradd --system --home /opt/daytrader --shell /usr/sbin/nologin daytrader

# /opt/lab belongs to daytrader; git refuses a repo owned by another user.
GIT="git -c safe.directory=/opt/lab"
if [ -d /opt/lab/.git ]; then
  $GIT -C /opt/lab fetch -q origin "$BRANCH"
  $GIT -C /opt/lab checkout -q -B "$BRANCH" FETCH_HEAD
else
  git clone -q --branch "$BRANCH" "$REPO" /opt/lab
fi
mkdir -p /opt/lab/data
python3 -m venv /opt/lab/.venv
/opt/lab/.venv/bin/pip install -q --no-cache-dir --upgrade pip
/opt/lab/.venv/bin/pip install -q --no-cache-dir -r /opt/lab/lab/requirements.txt

# Alpaca keys and SEC_USER_AGENT always follow the dashboard's .env, so
# re-running this after push-secrets.sh picks up new keys.
touch /opt/lab/.env
if [ -f /opt/daytrader/.env ]; then
  sed -i -E '/^(ALPACA_KEY_ID|ALPACA_SECRET_KEY|SEC_USER_AGENT|TIINGO_API_KEY)=/d' /opt/lab/.env
  grep -E '^(ALPACA_KEY_ID|ALPACA_SECRET_KEY|SEC_USER_AGENT|TIINGO_API_KEY)=' /opt/daytrader/.env >> /opt/lab/.env || true
fi
if [ -n "$BUCKET" ]; then
  sed -i -E '/^(LAB_S3_BUCKET|LAB_KEEP_LOCAL)=/d' /opt/lab/.env
  # small disk: history lives in S3 only, nothing cached under /opt/lab/data
  printf 'LAB_S3_BUCKET=%s\nLAB_KEEP_LOCAL=0\n' "$BUCKET" >> /opt/lab/.env
fi
echo "LAB_BRANCH=$BRANCH" > /opt/lab/branch.env
chown -R daytrader:daytrader /opt/lab
chmod 600 /opt/lab/.env

for v in ALPACA_KEY_ID ALPACA_SECRET_KEY SEC_USER_AGENT TIINGO_API_KEY LAB_S3_BUCKET; do
  grep -q "^$v=." /opt/lab/.env || echo "WARNING: $v is not set in /opt/lab/.env"
done

for u in lab-nightly.service lab-nightly.timer lab-fill.service lab-fill.timer lake-news.service lake-news.timer lake-nightly.service lake-nightly.timer; do
  install -m 644 "$HERE/$u" /etc/systemd/system/$u
done
systemctl daemon-reload
if [ "${LAB_TIMERS:-1}" = "1" ]; then
  systemctl enable --now lab-nightly.timer lab-fill.timer lake-news.timer lake-nightly.timer
else
  echo "LAB_TIMERS=0: timers installed but not enabled"
fi
echo "Installed. Start the first run now with: sudo systemctl start --no-block lab-nightly.service"
echo "Follow it with: journalctl -u lab-nightly -f"
