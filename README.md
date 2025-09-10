Kantan Game Responsive Checker

概要
- `https://kantan.game/easygame/list` の全ゲームを収集し、各ゲームページでゲーム領域を開始クリック→表示状態を判定します。
- 判定は「ゲーム要素(canvas/iframe等)のサイズ比」と「黒画素率」の2軸で行い、CSVとスクリーンショットを `reports/` に出力します。

セットアップ（このフォルダ内のみで完結）
1) Python venv を作成
   - `python3 -m venv .venv`
2) 依存をインストール
   - `.venv/bin/pip install -r requirements.txt`
   - `.venv/bin/python -m playwright install chromium`

使い方
- 例: 先頭20件のみ検査（ヘッドレス）
  - `.venv/bin/python scripts/check_kantan_games.py --limit 20`
- 画面を表示して動作確認
  - `.venv/bin/python scripts/check_kantan_games.py --limit 20 --headful`
- 出力
  - CSV: `reports/results.csv`
  - スクショ: `reports/screenshots/<id>.png`

判定基準（デフォルト・チューニング可能）
- ゲーム要素がコンテナの90%以上を埋め、かつ黒画素率<=0.3 → 正常
- ゲーム要素が75%未満、または黒画素率>=0.5 → 異常
- 中間値は安全側に倒して異常と判定

注意
- サイトのレイアウト変更や広告オーバーレイ等で誤判定する場合があります。その際は `scripts/check_kantan_games.py` 内のしきい値や要素探索ロジックを調整してください。

