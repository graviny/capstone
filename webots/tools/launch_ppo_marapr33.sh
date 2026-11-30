#!/bin/bash
# Waits until the ES/CEM trainers (tools/train_assign*.py) have exited, then starts PPO.
# Runs in its own process group; log: logs/ppo_marapr33_r0.txt
cd "$(dirname "$0")/.."
LOG=logs/ppo_marapr33_r0.txt
echo "$(date '+%F %T') waiting for train_assign processes to exit" >> "$LOG"
while pgrep -f 'tools/train_assign' > /dev/null; do sleep 60; done
echo "$(date '+%F %T') starting PPO" >> "$LOG"
exec /home/misys/capstone/.runtime/ppo-venv/bin/python tools/train_ppo.py \
  --train "logs/marapr33_nominal/train/*.json" "logs/marapr33_errors/train/*.json" \
  --val "logs/marapr33_nominal/validation/*.json" "logs/marapr33_errors/validation/*.json" \
  --out models/ppo_marapr33_r0 --workers 16 --iters 200 --episodes 16 --eval-every 5 \
  --torch-threads 4 --rng 0 >> "$LOG" 2>&1
