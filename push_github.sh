#!/usr/bin/env bash
# Upload Koval Bot to GitHub
# Usage:  bash push_github.sh https://github.com/USERNAME/REPO.git
# Run it inside the folder that contains koval_bot.py and khmer_food.py

set -e

REPO_URL="$1"
if [ -z "$REPO_URL" ]; then
  read -r -p "ដាក់ GitHub repo URL (ឧ. https://github.com/USERNAME/REPO.git): " REPO_URL
fi

if [ ! -f koval_bot.py ]; then
  echo "❌ រកមិនឃើញ koval_bot.py ក្នុង folder នេះ"; exit 1
fi
if [ ! -f khmer_food.py ]; then
  echo "⚠️ រកមិនឃើញ khmer_food.py (bot ត្រូវការវា) សូមដាក់វាក្នុង folder នេះ"
fi

# .gitignore: កុំបញ្ចូលអាថ៌កំបាំង និងទិន្នន័យ
if [ ! -f .gitignore ]; then
  cat > .gitignore <<'EOF'
.env
*.env
koval_data.json
__pycache__/
*.pyc
venv/
.venv/
EOF
  echo "✅ បង្កើត .gitignore"
fi

# requirements.txt
if [ ! -f requirements.txt ]; then
  cat > requirements.txt <<'EOF'
python-telegram-bot[job-queue]
httpx
tzdata
EOF
  echo "✅ បង្កើត requirements.txt"
fi

# ពិនិត្យថាមិនមាន key ក្នុងកូដ
if grep -nE "AIza[0-9A-Za-z_-]{20,}|[0-9]{8,10}:[A-Za-z0-9_-]{30,}" koval_bot.py >/dev/null 2>&1; then
  echo "❌ ឃើញដូចជា API key ឬ BOT_TOKEN ក្នុង koval_bot.py សូមលុបវាមុន Upload"
  exit 1
fi

[ -d .git ] || git init
git branch -M main
git add .
git commit -m "Update Koval Bot" || echo "ℹ️ គ្មានអ្វីថ្មីត្រូវ commit"

if git remote | grep -q "^origin$"; then
  git remote set-url origin "$REPO_URL"
else
  git remote add origin "$REPO_URL"
fi

git push -u origin main
echo "🎉 Upload រួចរាល់!"
