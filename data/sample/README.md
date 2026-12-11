# 合成サンプル（動作確認・自動テスト用）

提供ダミーデータと同じ列構成の、小さな合成データです（2講座・3募集回・約半年分）。
`python -c "import sys; sys.path.insert(0,'src'); from mkdash import sample; sample.write_csv(sample.generate(), 'data/sample')"` で作り直せます。

- 数値は乱数で作った架空のもので、実在の講座・実績とは関係ありません。
- 発注者の提供ダミーデータは `data/provided/` に置きます（リポジトリには含めません）。
  置くと、画面は自動で提供データを表示します。
