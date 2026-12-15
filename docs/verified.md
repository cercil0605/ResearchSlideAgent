# 検証状況

「動く」と言える範囲です。新しく確かめたら、日付と方法を書き足してください。

## 質問・対話モードと主張保持の統合（2026-12-15）

- Python 3.12 Docker・`uv sync --frozen --no-editable`で`pytest -q`は442件合格・skipなし（45.74秒）。macOS・Python 3.13では440件合格・環境依存2件skip（32.69秒）。両環境で`ruff check src tests scripts/render_spec.py`成功。依存の非推奨警告各1件。
- `tests/test_authoring_review.py`の20件で、不足の4分類、根拠と候補、質問数・重複、回答と既定値の区別、版の競合、所有者と資料の所属、骨組み、対象ページ変更の検出、素材一覧との連携を検査しました。通常のローカルMCPツール呼び出しから回答を保存し、生成結果へ判断の版を固定する経路も含みます。
- 未回答でも進むおまかせ、対話の重要な回答待ちをキャッシュ再利用前に止める制御、明示した保留で再開する経路、旧プロジェクトの互換性を確認しました。通常チャットの転記であり、発表者本人の回答や表示をサーバーが認証するものではありません。
- PR #26の`a28d24c`を`c3a59ed`として取り込みました。`tests/test_keep_claims.py`で前版の主張・表セルの消失、別ページへの移動、保存を止めない指摘、はみ出し時の修正順序を確認します。追加の数値・単位の検査は合成題材を使い、手法の条件が消えた場合と表記・配置変更を区別します。
- 数値検査は前版の本文・表との文字列表記の比較です。初稿で欠けた数値、画像内の文字、意味が同等の単位換算を網羅しません。ルールでは初稿前の条件整理と、数値表を編集可能な表として残すことを指示します。
- 公開スキーマと合成のレビュー例を照合し、MCP応答の二重表示を含むルール配布量の既存上限も通過しました。実際のClaude/Codexでの発表者役あり評価・無回答回帰、質問の有用性、品質・往復・時間の改善、PowerPoint実機は未確認です。

## 制作ルールの整理と表の出典確認（2026-12-14）

- Python 3.12 Docker・`uv sync --frozen --no-editable`でruff成功、pytestは401件合格・skipなし（42.93秒）。macOSは399件合格・既存の環境依存2件skip（32.04秒）。依存の非推奨警告各1件。
- 必須4文書の全文配布を維持し、workflowの重複・履歴・例を整理しました。合計95,421→64,984バイト、概算30,732→20,845トークン。各partの返事は概算10,794／10,759トークンです。実際のモデルの課金トークンではありません。
- `test_rule_responses_fit_when_the_client_shows_both_sdk_copies`で、MCP SDKの本文とstructuredContentを含む各応答が概算25,000トークン未満になることを検査します。全文の再構成とハッシュも従来のテストで維持します。
- `test_native_table_trace_warning_is_advisory_and_preserves_legacy_specs`は、元論文指定のある研究の表に出典対応がない場合だけ確認候補を返し、保存は止めないことを検査します。table向け引用済み・元論文指定なし・一般説明では指摘しません。
- 原文と本文の意味の対応、盲検評価での主張保持・往復数・実行時間の改善は未確認です。PowerPoint実機の表示も未確認です。

## 引用の案内と再試行の修正（2026-12-14）

- macOS・Python 3.13で`ruff check src tests scripts/render_spec.py`が成功、`pytest -q`は394件合格・2件skip（29.33秒）、依存の非推奨警告1件。skipはLibreOfficeとuvのPATHに依存する既存の確認です。
- `test_citation_guidance.py`は、出典のある表・説明図・本文の引用省略を引き続き拒否し、エラーで示したtarget_idと著者年を補うと受理することを確認します。PDF向け引用で自作扱いへの変更を勧めないことも検査します。
- `test_read_paper.py`はpart 1の`citation_setup`を著者年の登録前後で確認します。未登録なら不足情報と登録操作を返し、登録後はその値の引用例を返すことを検査します。
- 公開スキーマは説明文だけを追加し、型・必須条件・引用省略の範囲は変更していません。`test_package.py`でモデルとの一致を検査しています。
- Dockerの応答停止を評価担当へ相談し、依頼元の指示によるOrbStack復旧の連絡後、`docker info`が10秒以内に29.8.2を返すことを確認して再開しました。Python 3.12・`uv sync --frozen --no-editable`でruff成功、pytestは396件合格・skipなし（41.50秒）、依存の非推奨警告1件です。第2巡の盲検評価による品質・往復・時間の確認は未実施です。

## 初回生成と日本語PDFの修正（2026-12-13）

- 更新したDockerfileをビルドし、Python 3.12・`RSA_ENV=development`・`uv sync --frozen --no-editable`で`ruff check src tests scripts/render_spec.py`が成功、`pytest -q`は392件合格・skipなし（43.20秒）。依存の非推奨警告1件。Makefileにlintターゲットはありません。
- `test_read_paper.py`はUnicode対応表のない合成CIDフォントPDFを実際のPopplerで読み、日本語本文・図題・図の推定位置を確認します。CropBoxの原点が異なる場合も検査し、抽出器不在と空のPDFを明示的なエラーにすることを確認しました。
- `test_tools_read_crop_by_number_and_number_the_caption`は初回入力例を公開スキーマで検証し、切り抜きの`slide_binding`を使ったStore保存まで確認します。著者・年が未登録の場合はcitationを作らず、登録後の再取得で正しい引用を返すことも検査します。
- 更新したDockerイメージのPopplerで、日本語PDFの本文・見出し・図題が欠けずに描画されることを1ページ目で目視しました。実論文の正確な要約や生成品質の合格を示す確認ではありません。
- ルールの全文再利用、主要な比較・条件別の傾向・著者の結論の保持はルール文で指示します。品質・往復数・実行時間への効果は6回の盲検再評価待ちです。PowerPoint実機は未確認です。

2026-12-13: `test_approved_content.py`は59件合格、`ruff check src tests`も合格。内容指摘のPDF解析が例外を返しても保存でき、自己引用を外す提案が元PDFの切り抜き記録を持つ画像だけに出ることを追加確認しました。

```mermaid
flowchart LR
    subgraph OK[確認済み]
        A[自動テスト<br/>pytest 442件]
        B[PowerPoint形式の検証<br/>Microsoft公式SDK]
        C[Codex CLIで<br/>論文1本を完走]
    end
    subgraph PART[一部だけ]
        D[Claude Code<br/>生成まで]
        E[agy<br/>登録まで]
        F[PowerPointから保存したPDF<br/>表・改行の実測のみ]
    end
    subgraph NO[未確認]
        G[remote: Cloudflare / OAuth<br/>ChatGPTからの利用]
        H[ChatGPTデスクトップ<br/>Claude Desktop / Gemini CLI]
    end
```

## 自動テスト（CI で毎回実行、`.github/workflows/ci.yml`）

| 何を | どう |
|---|---|
| コード全体 | `ruff` と `pytest`（`tests/`） |
| 同梱の正本 | `scripts/template_smoke.py` |
| 生成した PPTX の形式 | Microsoft の Open XML SDK で検証（`tools/pptx-validator/`） |
| イメージ | ARM64 / AMD64 をビルドして GHCR に公開 |

テストが確かめていることの主なもの：

- 見本ページの複製、書式の保持、はみ出したときの拒否、40枚の生成、元ファイルを壊さないこと
- 表（1〜5列）の書式。色・罫線・文字サイズなどを変えた出力を検査が拒否すること
- 持ち主・期限・版番号の競合・ジョブ管理・入力検査・ブラウザ認証と CSRF
- 実際の HTTP 経由の MCP で、完成後に PPTX を取得できること
- local：許可フォルダ外・シンボリックリンク・`..`・相対パスの拒否。`rsa local` を実際に起動して完成まで進むこと
- 論文の読み取り（`tests/test_read_paper.py`）：合成 PDF で、全文・節・図表の一覧、part の分割（日本語の多いページも上限内）、句読点のない図題と本文中の言及の区別、図の範囲（図を含み、図題と本文を含まない）、`crop_pdf_region(figure=…)` の切り抜きと図番号の記録
- 往復の削減（`tests/test_round_trips.py`）：ルールの part が各2万トークン以内で、つなげると全文に戻ること。`patch_slides` の差し替え・追加・削除と、指定した位置どおりの並び。指摘の圧縮（説明文は同じ文面だけ1つにまとめる）。`enqueue_generation` が別スレッドの worker を待って PPTX と全ページの一覧画像を返し、時間切れでは途中の状態を返すこと

## 実際の AI エージェントでの確認

| 日付 | 内容 | 結果 |
|---|---|---|
| 2026-11-10 | Codex CLI、Docker の local、論文 He et al. "Deep Residual Learning"（CVPR 2016） | 登録→図の切り抜き→保存→生成→画像確認→修正まで完走。10枚 |
| 2026-11-10 | Claude Code、同じ条件 | 生成まで。利用上限で停止 |
| 2026-11 | agy | `make register AGENT=agy` で登録できることまで |
| 2026-11 | `make doctor` / `make smoke`、`mcp-agent.sh`（偽の codex で選択・中止を確認） | 動作 |

## 容量・はみ出し・矢印ラベル（2026-11-18）

`research-slide-agent:local` のコンテナに作業ツリーをマウントし、`RSA_ENV=development` で実行しました。

| 確認 | 結果・範囲 |
|---|---|
| `ruff check src tests` / `pytest -q` | 245件合格（2026-11-20）。Starlette依存の非推奨警告1件 |
| `tests/test_fit_capacity.py` | 英単語と禁則文字の折り返し、表の高さ超過と短縮後の生成、最小行高の保持、本文4行上限、配置ごとの容量、1ページ内の複数のはみ出し、縦横の合流ラベル、配置不能なラベルの拒否、1行より長い英単語の文字単位の折り返し、表の複数セル・図の複数の箱のはみ出しを全件返すこと |
| `tests/test_local.py` | 保存時の2ページ・計4枠の指摘が失敗ジョブの `output.problems` と一致。`get_job` / `get_preview` の `output` はオブジェクト、未完了では `null`。完成PPTXのローカル出力も確認 |
| `tests/test_state.py` | 240件の配置エラーを欠けずに保存。内部保存は従来のJSON文字列のまま |
| 同梱の作例 | `template_smoke.py`、卵の例、`preview_smoke.py`、research-quality、construction-regression の生成が成功。後者2つはLibreOfficeで画像化も成功 |
| PowerPointの形式 | .NET 8コンテナでMicrosoft Open XML SDKの検証を実行。正本・上記5出力・Transformer修正版の計7ファイルでエラー0件 |
| `scripts/container_smoke.py` | 実HTTPのMCP経由で5枚を生成し、PPTXをダウンロード。新しい `output` オブジェクトで成功 |
| Transformer論文の保存済み19枚 | 旧設計書の4枚目は表の必要高さ3.26インチ／使用可能2.95インチとして拒否。短縮済み設計書は生成・画像化が成功 |
| 修正版4・9枚目の画像を目視 | LibreOffice表示で、表と下の本文の重なり、K・VとQのラベル同士の重なりがないことを確認 |

前のセッションでユーザーがPowerPointから保存したTransformer資料と建設機械資料のPDFを使い、行高・折り返しを測りました。`prototypes.py` は本文の行高を文字サイズの1.1倍、表を1.17倍として見積もります。LibreOfficeでは表の行がより高く描かれるため、両者が一致するわけではありません。修正版PPTXのPowerPoint実機表示は未確認です。

これは保存済み設計書の再実行と回帰検査です。新規論文からの比較は次節に記録しています。「再生成2回以内」や「必要な事実の省略ゼロ」を保証する結果ではありません。Transformerの評価用資料には以前の内容面の指摘も残っています。

## DDPM論文からの比較（2026-11-20）

同じ論文・同じ依頼を別々のCodexワーカーに渡し、変更前と統合版で一度ずつ作成しました。依頼は「研究室の論文紹介として15分程度、おまかせで最後まで」。両者とも各サーバーのMCPだけを使い、リポジトリのコードは読まず、生成上限は8回、完成画像を全ページ確認して修正する条件です。

- 論文：Hoら『Denoising Diffusion Probabilistic Models』、arXiv:2006.11239v2、25ページ
- 変更前：`86270b3`（当時のmain）、`research-slide-agent:baseline`
- 統合版：`79037b7`（容量・重なり対応＋`get_template_info`軽量化）、`research-slide-agent:eval`
- 両DBに登録されたPDFのSHA-256は一致：`aee5e07a802e8dfd2a386374c94fd61d1d056cb7e1e0fec4f28e8120ff5d8505`

| 確認 | 変更前 | 統合版 | 根拠 |
|---|---:|---:|---|
| 保存成功 | 8回 | 6回 | DBの`specs` |
| 保存呼び出し（入力検証で未保存を含む） | 10回 | 8回 | ワーカー報告。未保存の呼び出しはDBに残らない |
| 生成ジョブ | 8回 | 3回 | DBの`jobs`、`payload.kind=generate`。各ジョブの`attempts`は1 |
| 失敗した生成ジョブ | 4回 | 0回 | DBの`state=failed` |
| 初めて生成に成功するまで | 3回 | 1回 | DBの生成ジョブの順序 |
| プレビュージョブ | 4回 | 3回 | DBの`payload.kind=preview`。生成回数には含めない |
| `patch_slide` | 0回 | 0回 | ワーカー報告とDBの`patches`が一致 |
| 最終枚数 | 17枚 | 本編17枚＋補足2枚 | 最終保存の設計書・PPTX |
| 最初のツール呼び出しから最終生成の完了確認まで | 9分58秒 | 8分32秒 | ワーカー報告。後続の最終画像確認時間を含まない |

変更前の失敗4件は全て`LAYOUT_REQUIRES_USER_CHANGE`でした。1回目は11〜13枚目の表脚注と14〜16枚目の画像caption不一致、2回目は11枚目の表の高さと14〜15枚目の本文、3回目は画像確認後に補足した15・17枚目の本文、4回目は17枚目の本文です。

統合版は保存時の指摘を読んで、最初の生成前に設計書を2回修正しました（生成対象は保存版3・5・6）。ワーカーは枠名と必要・許容行数を使って本文を再配分し、最終保存の`fit_problems`は0件と報告しています。引用表記の入力検証では、改行前後に半角スペースが必要という原因が文言から分からず、修正を繰り返した点も報告されました。統合版の保存呼び出し8回には、ワーカー自身の記録処理の失敗による重複1回が含まれます。

両ワーカーは個別の全ページ画像を確認済みと報告しました。引き継ぎ後にも、全36枚の縮小一覧を目視し、PPTXの全文と論文本文・Table 1〜3・実験条件を照合しました。

| 内容・見た目 | 確認できたことと残件 |
|---|---|
| 内容 | 両版とも目的→順過程→ノイズ予測の学習→生成→評価→限界の説明がある。FID 3.17、テスト集合基準5.24、損失比較13.22／13.51／3.17、LSUNの比較値は論文と一致 |
| 評価の条件 | 無条件生成、1000段、各最終実験は学習1回・最小FID時点での報告を記載。統合版は大型モデルと通常モデルの違い、バッチ全体の生成時間も明記 |
| 省略 | 両版とも比較表は原表の抜粋で、全行は載せていない。統合版の損失の重み変更は定性的な説明。補足に式があるが、導出や補間実験の詳細は本編にない |
| 重なり・欠け | 一覧の目視では、目立つ重なりや本文の欠けは見当たらない。画素単位の自動検出やPowerPoint実機での確認ではない |
| 残る体裁 | 両版に欧文の不自然な字間。統合版12枚目の`L`・18枚目の語尾だけの改行、15枚目の小さいグラフ軸文字。変更前5枚目の画像と14枚目のコラージュも細部が小さい |

証拠はローカルの`~/ResearchSlides/eval/`に保持しています。`baseline/.rsa-data/state.sqlite3`と`eval/.rsa-data/state.sqlite3`を読み取り専用で集計し、`review/server-evidence.json`にジョブごとの結果・最終PPTXのSHA-256を保存しました。最終出力は次の組み合わせの`outputs/<project>/<job>/presentation.pptx`です。

| 版 | project | 最終job |
|---|---|---|
| 変更前 | `0c121e7a98f445f9b8519a9d9b64fe1f` | `bff0f730185e4c938f9526a6b70de96b` |
| 統合版 | `ce07b43463b548839c6ab458bd8d837b` | `ebadb465af4d455f874d839c2c7b4e66` |

今回の1回では失敗生成が減りました。ただし容量対応と軽量化を同時に入れており、個々の効果は分離できません。生成内容・配置・枚数も異なり、モデルの厳密な同一設定は記録されていません。総トークン使用量・費用・弱いモデルでの成功率・15分の通し練習は未計測です。

追加の[内容照合](ddpm-content-review.md)では、統合版19枚の可視テキスト・表・式と論文の根拠箇所を対応付けました。主要数値・学習と生成の手順に明白な誤りは見つかりませんでしたが、10枚目の「5万枚でスコアを計算」の対象が曖昧で、9・12・15枚目にも説明を明確にする余地があります。測定に使ったPPTXは修正していません。

引き継ぎ後の統合版確認では、読み取り専用で作業ツリーをDockerへマウントし、`uv sync --frozen --no-editable`後に`ruff check src tests scripts/measure_llm_payload.py`が成功、`pytest -q -p no:cacheprovider`は250件合格（Starlette依存の非推奨警告1件）でした。

## 実際の論文での図の範囲（2026-11-23）

手元の4論文（DDPM、Attention、建設機械、公平性テスト）で `read_paper` の図の一覧を作り、範囲どおりに切り抜いた画像を目で確認しました。図41件のうち38件に範囲が付き、34件は図だけ、4件は節見出し・隣の表・隣の図の端・前の図題の1行が少し入りました。残り3件（文字で書かれたアルゴリズムなど）は範囲なしです。合成 PDF のテストは、この精度を保証しません。画像だけの PDF（スキャン）は未確認です。

## 未確認
- `enqueue_generation` の待機（生成120秒・画像化180秒まで）が、実際のクライアント（Claude Code・Codex・Gemini CLI・ChatGPT）のツール時間切れや、remote の HTTP 時間切れに収まるか。テストは同じプロセスの worker だけで確かめている
- `read_paper`・`patch_slides`・一覧画像を使った、実際の AI エージェントでの往復回数とトークン数

- **修正版のPowerPoint実機表示**と、全ページ・各種フォントでの表示（完成画像は LibreOffice の近似表示です）
- **remote 一式**：Cloudflare Access の初回ログインとトークン更新、OAuth 方式、ChatGPT からの添付取り込みと表示
- ChatGPT デスクトップ（Codex / Work モード）、Claude Desktop、Gemini CLI での生成
- DDPM比較の反復試行、別の論文・別のモデルに広げた品質や再現性
- `make build` / `make update` の通し実行

## 内容指摘と計画段階の発表（2026-12-12）

`tests/test_approved_content.py`は合成題材を使い、評価用論文の正解リストや教授OK版のPPTXを読まずに作成しました。

| 確認 | 結果・範囲 |
|---|---|
| Docker内の`uv sync --frozen`、`ruff check src tests`、`pytest -q` | Python 3.12、`RSA_ENV=development`で363件合格、skipなし。Starlette依存の非推奨警告1件。MakefileにlintターゲットはないためCIと同じruffを実行 |
| macOSの`pytest -q` | Python 3.13で361件合格、任意の2件はLibreOffice不在・uvがPATHにないためskip。上記Dockerで両方も合格 |
| 軸・結果・具体例・刺激 | 本文の語の有無、mismatch・partialの概要／まとめへの指摘、手法全体のexample、参照した合成PDF本文によるstimulusの指摘、刺激より先の結果の拒否。節をまたぐ指摘がpatchでも返ること |
| 表紙と引用 | 登録著者名との空白を除く照合、氏名と所属の逆転、所属略記、丸括弧の引用候補と引用でない括弧の区別 |
| 自己研究の図 | 元PDFの切り抜き図がcitationなしで保存・patch・生成でき、図番号が残ること。写真・他論文の図・別資料の画像には例外を広げないこと |
| まとめと計画段階 | overviewをまとめに使う生成・再検査。結果ページなしのplanを保存からworker生成まで確認。completed・preliminaryの結果要件を維持。計画の数値は見直す候補として返す |
| 互換性・配布物 | `examples/*.slidespec.json`の全件、生成スキーマの一致、ルール4文書と配布wheel、指摘6項目の形を検査 |
| `scripts/template_smoke.py` | 成功。正本と対応表、書式版は変更なし |
| Microsoft Open XML SDK | .NET 8コンテナで正本、template_smoke出力、合成plan出力、overviewを使った合成まとめ出力の4ファイルがすべてエラー0件 |

これは型・文字列・生成形式の回帰検査です。実論文を使った反復生成、教授役によるyes/no評価、オーナーの確認、PowerPoint実機の表示は未確認です。
語の一致が研究の主張を正しく保持したことや、考察の深さを保証するものではありません。

## 素材確認・5列表・強調（2026-12-12）

段階1のブランチを基点に、合成の試験用データで確認しました。教授OK版PPTXと評価用の正解リストは参照していません。

| 確認 | 結果・範囲 |
|---|---|
| `uv sync --frozen`、`ruff check src tests scripts/render_spec.py`、`pytest -q` | Python 3.12 Docker、`RSA_ENV=development`で384件合格、skipなし（42.08秒）。Starlette依存の非推奨警告1件 |
| `tests/test_stage2_authoring.py` | 確認リストの対象ID・並替後のページ番号、入手済み除外、リストだけのpatch、MCPのregister_local_fileから自作写真を保存・生成して未入手一覧を返すこと、PDF切り抜きを自作とする指定の拒否 |
| 同上の強調検査 | 本文・表セルのaccent1、1・3・4ランの指定と3ラン超の指摘、保存が止まらないこと、表セルの文字数上限と任意の色の拒否 |
| `tests/test_fit_capacity.py` | 4列×5行・5列×3行を1枚の編集可能な表で生成。列幅の文字量への追従、左右揃え、文字サイズ、最下段罫線、列数別の行数上限と超過、折り返しのはみ出し、セルを行の拡張情報より前へ並べるOpen XMLの順序 |
| 合成例の生成・画像化 | `scripts/render_spec.py examples/stage2-authoring.slidespec.json --output artifacts/stage2-check --render`が成功。表2枚と本文強調1枚の全3ページをLibreOffice画像で目視し、表の重なり・欠けがなく、左右揃えと青のテーマ強調を確認 |
| Microsoft Open XML SDK | .NET 8コンテナで`artifacts/stage2-check/presentation.pptx`を検査し、エラー0件 |

試験用PPTX・PDF・各ページPNG・一覧画像は`artifacts/stage2-check/`に生成しました。正本と対応表は変更していません。
PowerPoint実機、実論文からの反復生成、実際のクライアントによる質問の回数と回答なしでの進行、教授役・オーナーの評価は未確認です。

## はみ出し修正時の内容保持（2026-12-13）

架空の一般的な測定手法の比較だけを新しいテストに使いました。承認済みスライドと評価用の正解リストは参照していません。

| 確認 | 結果・範囲 |
|---|---|
| Python 3.12 Docker、`uv sync --frozen`、`ruff check src tests`、`pytest -q` | 409件合格、skipなし（53.54秒）。Starlette依存の非推奨警告1件 |
| `tests/test_keep_claims.py`（追加17件） | 結果・考察・まとめの箇条書き、段落内の一文、表セルの消失を指摘。初回・同内容の再保存、移動、段落の分割・結合、表への移動、全半角等の表記変更では指摘しないことを確認 |
| 同上 | 削除済みスライドの元IDと文が部分更新の簡略応答にも残ること、否定・符号・小数点・割合の変更を類似度で見逃さないこと、旧schemaの保存版を比較元にしても保存できることを確認 |
| はみ出し指摘 | 文字・表の行数・表の必要高さの超過について、保存時と生成失敗時の`fix_example`と説明が共通の修正順序を返すことを確認 |
| 既存の検証 | `scripts/template_smoke.py`合格、`node --test scripts/publish-deployment.test.cjs`は4件合格、`npm ci --ignore-scripts`とUIビルド成功 |

意味の同じ言い換えを完全に判定する検査ではありません。実論文からの反復生成、主張の保持率や呼び出し回数の再測定、PowerPoint実機での表示は未確認です。

## LLM に渡す量（2026-11-20）

`scripts/measure_llm_payload.py` で、ツールを実際に呼んだときの返事の長さを測りました。トークン数は「全角1文字=1、それ以外4文字=1」の概算です。

| 返事 | 変更前 | `get_template_info` 軽量化後 |
|---|---|---|
| ツール定義（remote 23個、毎回） | 24,065字（約6.0k） | 同じ |
| `get_authoring_context` | 35,959字（約27.0k） | 同じ |
| `get_template_info` | 85,666字（約23.0k） | 24,969字（約7.3k） |
| `save_slide_spec` の返事（合成8枚） | 4,844字（約1.3k） | 同じ |

`pytest -q` は、`pdftoppm` が無い macOS で PDF 描画の11件を除き合格しました（変更前も同じ11件が失敗）。

容量の目安（`slot_capacity`）を加えた統合版では、`get_template_info` は 41,453字（約11.7k）でした。引き継ぎ後にも両イメージで再測定し、変更前の85,666字（概算22,966トークン）に対して51.6%減、統合版の概算は11,700トークンでした。容量の表のぶん、軽量化だけの場合より約16,500字増えています。

統合版のツール定義は24,632字（約6.2k）、`get_authoring_context`は35,959字（約27.0k）、合成8枚の`save_slide_spec`の返事は5,068字（約1.4k）でした。上の表の「同じ」は軽量化だけの変更に対する結果です。DDPMの生成比較は前節の範囲で実施しましたが、実際の会話全体の入力トークンや品質改善を示す測定ではありません。
