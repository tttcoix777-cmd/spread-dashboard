# 統合サヤ管理

Viewer V2の連続系列・線切れ修正・ロール方式比較と検証は [README_VIEWER_V2.md](README_VIEWER_V2.md) を参照してください。V1の年限別表示と原本価格を維持します。

金・銀・プラチナの独立Viewer（価格データ・計算仕様・テスト・公開先の違い）は [README_VIEWER.md](README_VIEWER.md) を参照してください。

銀−プラチナ **固定V3** / 日経225−NYダウ **Candidate C2** の統合ダッシュボードです。

公開画面: `dist/` / TFX自動更新: `auto_update/`。
- 取引所CFDの公式確定日足をGitHub Actionsから毎日10:30 JST頃に取得します。
- 日経ダウ: `auto_update/update_dow_nikkei.py` → `dist/dow-nikkei-status.json`
- 銀−プラチナ: `auto_update/update_metals.py` → `dist/silver-platinum-status.json` と `dist/silver-platinum.csv`
- **既存のV3およびB/C2の売買ロジックとパラメータを変更しません。** 銀−Ptの確定終値V3候補、日経ダウC2の候補を同じ画面で確認できます。
- 未更新・整合性エラーのときは保存済み日足を「過去参考値」として示し、新規候補を停止します。
- 自動更新はデータ収集と表示のみ。**注文・口座連携は一切ありません。** 実建値は手入力です。

公開画面: https://tttcoix777-cmd.github.io/spread-dashboard/

設定・運用・障害対応は [README_AUTO_UPDATE.md](README_AUTO_UPDATE.md) を参照してください。

## 原油監視（独立Viewer）
ドバイ原油先物（TOCOM、夜間引けの報道代表限月）と原油ETF（TFX C27/JPY、確定終値）の1セット円サヤを表示。比率1:5/6/7、平均5/10/20、限月指定、±1σ/±2σ、CSV出力。欠損や限月・時間区分変更で線と平均を切る。夏時間は約1時間の終了時刻差がある。既存V3/C2の計算や売買判定には一切使わない。
`dist/oil-data.json` は確認済み履歴。既存の定期更新から独立ステップ `auto_update/update_oil.py` がTFX公式日報終値と日別の原油夜間引け報道を照合し、欠損・不一致時は既存の値を保持して画面に状態を表示。報道の代表限月は日々変わり得るため連続限月価格として扱わない。C27の取引最終日を過ぎた場合は手動の次年限確認を要求する。取引時刻は原則であり短縮取引を含む場合がある。売買シグナル・バックテスト・注文はなし。
