# 06 内容

スライドの「中身」をどう作り、どう確かめているかです。

## 役割分担

```mermaid
flowchart LR
    subgraph AI[AIエージェントの仕事]
        R[論文を読む] --> D[説明の順番と粒度を決める]
        D --> V[ページごとに図の役割を決める]
        V --> W[見出しと短い文を書く]
        W --> SC[保存前に自己点検]
        SC --> L[完成画像を見て直す]
    end
    subgraph SV[サーバーの仕事]
        RU[ルールを渡す]
        IN[資料を検査して渡す]
        CK[形を検査して指摘する]
    end
    RU -.-> R
    IN -.-> R
    SC -.-> CK
```

**内容の良し悪しを判断するのは AI だけです。** サーバーの指摘は「形」の指摘で、`content_review: not_performed`（内容は見ていない）と明記して返します。

## AI に渡すルール

質問と対話の記録は[10](10-authoring-dialogue.md)にあります。意味上の不足を4分類するのはLLMで、サーバーは質問の候補・根拠・内容への影響と、回答の状態・骨組みを保存します。
通常チャットを入口にし、読解で解決する点や、内容を変えない確認をユーザーへ回さない仕組みです。本人の直接回答をサーバーが認証したという意味ではありません。

`get_authoring_context` が、次の4文書を全文で渡します。1回の返事が Claude Code の MCP 出力上限（約2.5万トークン）を超えないよう、2つの part に分けます（`round_trips.py` の `RULE_PART_TOKENS`）。文書が長すぎるときは `## ` の見出しで区切ります。原本は `plugins/research-slide-agent/skills/research-slides/references/` です。

| 文書 | 中身 |
|---|---|
| `authoring-workflow.md` | 作り方の手順 F01〜F07 |
| `professor-guidelines.md` | 教授の明示ルール G01〜（構成、図、引用、表など） |
| `presentation-guidelines.md` | 過去の発表資料から読み取った説明のしかた |
| `canonical-skeleton.md` | 設計書（SlideSpec）の書き方 |

同じ会話に取得済みの全文があれば、制作段階ごとの再取得は求めません。履歴の説明と重複した制作例を整理し、
原文の主要な比較・条件別の傾向・結論を先に保持してから、追加の解釈や確認候補を扱う手順にしています。
警告は確認候補であり、警告を消すためだけに版を増やすことは求めません。
制作ワークフローは、教授・過去資料・入力手順の説明を重複させず、F01〜F07の制作順序へ整理しています。
F01では原文の要点・根拠・掲載先を先に対応させ、F06で掲載本文と照合するよう求めています。
必須4文書の全文・ハッシュ・優先関係は維持します。1partの本文予算を12,000概算トークンとし、
MCPクライアントが本文とstructuredContentを両方表示する場合にも余裕を残します。`reading_instruction`は取得済みpartへ戻らず次へ進む案内です。

作り方の手順（F01〜F07）：

```mermaid
flowchart LR
    F1[F01<br/>論文から<br/>説明の骨格] --> F2[F02<br/>粒度と順序]
    F2 --> F3[F03<br/>図の役割]
    F3 --> F4[F04<br/>見出しと文]
    F4 --> F5[F05<br/>実験と結果を<br/>対応させる]
    F5 --> F6[F06<br/>保存前の<br/>自己点検]
    F6 --> F7[F07<br/>完成画像で<br/>仕上げ]
```

基本の構成は「表紙 → 概要 → 背景 → 関連研究 → 目的 → 手法 → 実験 → 結果 → 考察 → まとめ」です。

`presentation_metadata.stage=plan`では結果・考察の節と概要・まとめのresult役割を必須にしません。
動作確認はvalidation節（実験・指標の後）、今後の計画はplan節（まとめの前）へ分けられます。
省略時のcompletedとpreliminaryでは従来どおり結果・考察と結果の図表が必要です（`models.py`）。

## 論文から設計書まで

```mermaid
flowchart TD
    P[論文PDF] -->|検査して登録| S1[source_id]
    S1 -->|read_paper| T[全ページの本文<br/>1〜3回]
    S1 -->|read_paper| L[図・表の一覧<br/>番号・ページ・範囲]
    L -->|crop_pdf_region figure=| F[切り抜いた図<br/>新しいsource_id]
    T --> SP[設計書]
    F --> SP
    S1 -->|著者・年| C[引用]
    C --> SP
```

- 切り抜いた図は、元の PDF の著者・年を**自動で引き継ぎます**。図ごとに入力は不要です。
- 設計書の引用は、登録した資料の著者・年と**一致しないと保存できません**（`SOURCE_METADATA_MISMATCH`）。
- 本文は切り詰めずに全部返します。1回の返事は約2万トークンまでで、超える論文は part に分かれます（`paper.py` の `PART_TOKENS`）。Claude Code の MCP 出力上限（約2.5万トークン）に収めるためです。
- 図の範囲は、図題の位置と周りの本文行から推定します（`paper.py` の `_inventory_page()`）。2段組みは論文全体で判定し、ページの上下に繰り返し出る柱は区切りとして扱います。表は表として作り直すため、範囲は返しません。
- 文字で書かれたアルゴリズムなど、範囲が決められない図は `region: null` です。そのときは `render_pdf_page` で見て範囲を指定します。

## 受け付ける資料

| 項目 | 上限・条件 |
|---|---|
| 種類 | PDF、PPTX、PNG、JPEG、CSV（UTF-8）、XLSX |
| 1ファイル | 20 MiB |
| 1つの作業場所 | 登録資料10件、切り抜き図80件、合計100 MiB |
| PDF | 暗号化なし、500ページまで |
| Office | マクロ、外部リンク、埋め込みバイナリは拒否 |

（`files.py`、`store.py` の `register()`）

## 設計書を保存したときの検査

```mermaid
flowchart TD
    S[save_slide_spec] --> A{型は正しい?<br/>40枚まで・順番が連続など}
    A -->|いいえ| E1[拒否]
    A -->|はい| B{版番号は最新?}
    B -->|いいえ| E2[SPEC_VERSION_CONFLICT]
    B -->|はい| C{引用・画像は<br/>登録済みの資料?}
    C -->|いいえ| E3[拒否]
    C -->|はい| F[生成と同じ計算で<br/>配置を試す]
    F --> D[保存して指摘を返す]
```

返す指摘の例：

| コード | 意味 |
|---|---|
| `EMPTY_FIGURE_FRAME` | 図枠のある見本（method・overview・results_figure）を図なしで使った。空の枠が残るので、文字だけの見本にするか、情報を足す図を入れる |
| `TRIVIAL_DIAGRAM` | 分岐もラベルもない3つ以下の箱の図。本文の繰り返しなので、消すか原図にする |
| `VISUAL_LAYOUT_UNSUPPORTED` | 選んだ見本に図や表の枠がない |
| `SHARED_CONTENT_TARGET_REVIEW` | 複数の役割（入力・処理など）が同じ本文枠を指している |
| `METHOD_FIGURE_LAYOUT_REVIEW` | 手法のページが図の説明だけになっていないか |
| `ADJACENT_TABLE_MERGE_REVIEW` | 隣のページの表とまとめられそう |
| `LAYOUT_WILL_FAIL` | このまま生成すると配置の検査で失敗する。`pages[].fit_problems` の各項目を直す |
| `THESIS_THREAD_REVIEW` | thesisかthesis_termsの語が、関連研究・目的・まとめのいずれかの本文にない |
| `UNEXPECTED_RESULT_DROPPED` | mismatch・partialの結果本文から抽出した語が、概要かまとめの本文にない |
| `CONTENT_DROPPED_ON_FIX` | 直前の版の結果・考察・まとめにあった文が、新しい版の本文・表に見つからない |
| `METHOD_EXAMPLE_MISSING` | 手法の節全体（example節を含む）にexampleの対応付けがない |
| `STIMULUS_MISSING` | 参照PDFに問い・指示などの語があるのに、本編の実験にstimulusの対応付けがない |
| `COVER_NAME_ORDER` | 登録した著者名より前に所属を示す語がある |
| `AFFILIATION_ABBREVIATED` | 表紙の所属に「高専」やUniv.等の略記がある。正式名称は推測しない |
| `CITATION_FORMAT` | 本文・表に著者年や年だけの丸括弧表記がある。年だけの表記には引用でない候補も含む |
| `SELF_CITATION_REVIEW` | own_researchで、サーバーの切り抜き記録が元PDFと一致する図に画像向けcitationがある |
| `SUMMARY_KEY_VISUAL_MISSING` | 研究のまとめに画像・説明図のどちらもない |
| `TABLE_SOURCE_REVIEW` | primary_source_idのある研究の本編で、ネイティブ表にtable向けcitationがない。元表由来か、独自の比較表かを見直す候補 |
| `QUANTITY_DROPPED_ON_FIX` | 結果・考察・まとめ以外の本文・表で、前版の数値と単位の表記が現在の本文・表にない |
| `PLAN_RESULT_REVIEW` | planの結果節、または概要・まとめのresult本文に数値がある。目標値と実測値を人が区別する |
| `EMPHASIS_OVERUSE` | 本文と表セルを合わせ、emphasis=trueのランが1ページ3か所を超えた |

図のない通常ページは、それだけでは指摘しません。研究のまとめには上記の専用指摘があります（`prototypes.py`の`authoring_feedback()`→`content_feedback.py`の`content_warnings()`）。

新しい内容指摘はすべて`code`・`slide_id`・`slot`・`evidence`・`fix_example`・`deterministic`を持ちます。
`evidence`は問題の本文・表記で、役割や画像自体がない指摘では空文字です。`deterministic=true`は登録名の前後関係や役割・画像の不在を確定できる場合です。
語の一致や略称の候補はfalseで返します。語が一致しても主張を正しく保持できた証明にはならず、同義語は一致しないことがあります。
`TABLE_SOURCE_REVIEW`もfalseです。表の由来や必要な表番号を自動確定せず、出典の捏造を求めません。元論文の指定がない従来の設計書や一般説明ではこの指摘を追加しません。
題名・小見出し・図題は軸や結果の本文照合から除きます。これらの内容指摘は保存を止めません。
刺激の指摘に使うPDFの読み取りが失敗した場合も、その資料の内容照合だけを省いて保存を続けます。
新しい役割を省略した既存設計書も保存できますが、stimulusを指定した設計書では各実験の結果より前に本編の実験方法で示す必要があります。

own_researchでも引用省略は`primary_source_id`のPDFから切り抜いた画像だけです。保存時にサーバーの切り抜き記録と照合し、写真や他論文の図には認めません。
元論文の図番号の検査は維持します。`primary_source_id`を省略した場合は従来どおり画像ごとのcitationが必要です。
自己研究でもsource_referencesを付けた本文・表・説明図は引用が必要です。保存検査の引用要件は変更せず、
公開スキーマの説明とエラーに、正しいtarget_id・入れ子のsource・登録した著者年の使い方を示します。
ルールでは実装上の特徴と利用者への利点のつながり、原文で並列に挙げられた改善対象、観察と著者の解釈の区別を明記しています。
元表を編集可能な表へ組み直す場合も、引用のlocatorと近くの見出しに元の表番号を残すよう求めています。

PDF から切り抜いた図（`crop_pdf_region`）の図題には、論文の図・表番号が必要です。図題になく、`crop_pdf_region(figure=…)` で切り抜いた図ならその番号を、そうでなければその図の引用 locator（例 `p.5 Fig.7(a)`）の番号を使い、保存時に図題の先頭へ付けて `authoring_feedback.figure_numbers_added` で知らせます。どちらにもなければ `FIGURE_NUMBER_REQUIRED` で保存できません（`figures.py` の `number_captions()`）。利用者が渡した写真には求めません。

ほかに、見出し枠に見本の文字が残っているページ（`inherited_headings`）と、研究発表で各ページに必要な役割のうち足りないもの（`missing_page_roles`）も返します。
`patch_slides`でも、軸・想定外の結果・具体例・刺激に関する節をまたぐ指摘は、変更していないページを含めて返します。

保存し直しでは、直前に保存した版の`results`・`discussion`・`summary`（まとめに当たる節）の本文段落と表セルを比較します。
箇条書きや文が新しい版のどのスライドの本文・表にも見つからなければ、`CONTENT_DROPPED_ON_FIX`を返します。
`slide_id`と`slot`は元の掲載先で、削除済みスライドも対象です。`evidence`には消えた文を返します。
段落内は日本語の句点等と英語の文末記号の後の空白、改行で区切ります。表はセルごとに比較します。
全スライドを照合するので移動・分割・結合を許容し、全半角・大文字小文字・空白・句読点等の表記差を除いて比較します。
数値の小数点・符号・割合記号は保持します。題名・小見出し・図題・ノートは本文の代わりにしません。
意味を変える推測やLLMは使いません。`deterministic=true`は正規化した文字列の不在を示し、主張の消失を確定するものではありません。
同義語への言い換えなど、文字列が変わる修正でも警告が出るため、新しい掲載先と主張を照合する必要があります。
初回保存では比較せず、保存を拒否した版は比較元にしません（`store.py`の`save_spec()`、`content_feedback.py`の`dropped_content_warnings()`）。
`QUANTITY_DROPPED_ON_FIX`は手法・実験等の設定値にも同じ方針を適用します。SI系の単位、割合、人数・回数等の表記を照合し、全半角・大文字小文字・値と単位間の空白を正規化します。
表の見出しへ単位を分けた場合や単位換算でも候補が出るため、数値の意味の消失を自動確定しません。原文での重要度の判定や、初回草稿で省いた値の検出ではありません。

未入手の素材や著者の確認事項は、設計書の`author_requests`へ保存できます。対象は現在あるslide_idで、item・reasonとstatusを持ちます。
生成完了時の`output.missing_author_requests`と生成報告には、missingの項目だけが対象ページ番号付きで返ります。確認リストだけのpatchも可能です。
これは外部へ自動で依頼を送る機能ではなく、未入手でも生成を止めません。質問・素材依頼の文面は配布ルールにあります。

利用者の自作写真・画面にはcitationの`attribution`を使えます。author/yearとの併記は拒否し、登録画像自身への出典であることとPDF切り抜きでないことを保存時に検査します。
自作かどうかをサーバーが推定することはありません。通常の文献は従来どおり著者・年が必要です。

`pages[].fit_problems` は文字枠の必要行数と入る行数、表の行数上限や必要高さ、図の配置の問題を返します。登録済みの原図を使うページも検査します（`store.py` の `save_spec()` → `prototypes.py` の `authoring_feedback()` / `build_slide()`）。はみ出しがあっても保存はできます。必要な事実を残したまま文や配置を見直し、指摘を解消してから生成します。この検査は実際の描画や内容の評価ではありません。

## なぜこうしたか

- ルールをサーバーから配ると、どの AI エージェントにも同じ版のルールが届きます。文書ごとのハッシュも返すので、どの版を使ったか追えます。
- サーバーは内容を判断しないので、指摘は「確認のきっかけ」です。合否ではありません。
