# 画面の数値と Excel（SUMIFS）の照合

| 指標 | Excel | アプリ | 一致 |
|---|---|---|---|
| D-2026A 本申込の実数（概要「実績」） | 3,840.00 | 3,840.00 | 一致 |
| D-2026A 差（目標−実績） | 5,160.00 | 5,160.00 | 一致 |
| D-2026A 達成率 | 42.6667% | 42.6667% | 一致 |
| D-2026A 自然検索の申込ボタンのクリック率 | 19.6560% | 19.6560% | 一致 |
| D-2026A 検索広告の申込完了率 | 21.1722% | 21.1722% | 一致 |
| D-2026A 検索広告（Google広告）の広告費 | 1,420,392.00 | 1,420,392.00 | 一致 |
| D-2026A 検索広告の CPA（GA4の本申込基準） | 1,638.28 | 1,638.28 | 一致 |
| 全期間の本申込（補正後）の合計 = 実数の合計 | 45,883.00 | 45,883.00 | 一致 |
| B-2026A の広告費の合計 | 5,053,541.00 | 5,053,541.00 | 一致 |

| 指標 | Excel の式 |
|---|---|
| D-2026A 本申込の実数（概要「実績」） | `=SUMIFS(applications_daily!D:D,applications_daily!C:C,"D-2026A")` |
| D-2026A 差（目標−実績） | `=SUMIFS(course_master!I:I,course_master!D:D,"D-2026A")-C2` |
| D-2026A 達成率 | `=C2/SUMIFS(course_master!I:I,course_master!D:D,"D-2026A")` |
| D-2026A 自然検索の申込ボタンのクリック率 | `=SUMIFS(ga4_daily!H:H,ga4_daily!$B:$B,"/course-d/",ga4_daily!$A:$A,">=20260901",ga4_daily!$A:$A,"<=20261130",ga4_daily!C:C,"Organic Search")/SUMIFS(ga4_daily!D:D,ga4_daily!$B:$B,"/course-d/",ga4_daily!$A:$A,">=20260901",ga4_daily!$A:$A,"<=20261130",ga4_daily!C:C,"Organic Search")` |
| D-2026A 検索広告の申込完了率 | `=SUMIFS(ga4_daily!I:I,ga4_daily!$B:$B,"/course-d/",ga4_daily!$A:$A,">=20260901",ga4_daily!$A:$A,"<=20261130",ga4_daily!C:C,"Paid Search")/SUMIFS(ga4_daily!H:H,ga4_daily!$B:$B,"/course-d/",ga4_daily!$A:$A,">=20260901",ga4_daily!$A:$A,"<=20261130",ga4_daily!C:C,"Paid Search")` |
| D-2026A 検索広告（Google広告）の広告費 | `=SUMIFS(ads_daily!H:H,ads_daily!E:E,"D-2026A",ads_daily!B:B,"Google広告")` |
| D-2026A 検索広告の CPA（GA4の本申込基準） | `=C7/SUMIFS(ga4_daily!I:I,ga4_daily!$B:$B,"/course-d/",ga4_daily!$A:$A,">=20260901",ga4_daily!$A:$A,"<=20261130",ga4_daily!C:C,"Paid Search")` |
| 全期間の本申込（補正後）の合計 = 実数の合計 | `=SUM(applications_daily!D:D)` |
| B-2026A の広告費の合計 | `=SUMIFS(ads_daily!H:H,ads_daily!E:E,"B-2026A")` |

Excel ファイルは data/local/excel_check.xlsx に作ります（提供データを含むため、リポジトリには含めません）。
