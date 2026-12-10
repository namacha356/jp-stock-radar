"""Daily Shonen & Seinen Rising Manga Spotlight (少年・青年限定 / 最近の注目作・SF・重厚系重視 / 日替わり1〜2作品)."""

from __future__ import annotations

import hashlib
import unicodedata
from datetime import datetime
from typing import Any

import httpx

from app.collectors.common import SourceFetchResult, clean_text, normalize_title_key
from app.db import JST, today_jst_str

ANILIST_URL = "https://graphql.anilist.co"
GBOOKS_URL = "https://www.googleapis.com/books/v1/volumes"
WIKI_API_URL = "https://ja.wikipedia.org/w/api.php"

EXCLUDED_DEMO_TAGS = {
    "Shoujo",
    "Josei",
    "Boys' Love",
    "Yaoi",
    "Otome",
    "Girls' Love",
    "Yuri",
}

# Substring guards against spin-offs / sequels of long-running classic franchises
MAINSTREAM_EXCLUDE_SUBSTRS = (
    "ジョジョ",
    "魔入りました",
    "刃牙",
    "バキ",
    "キン肉マン",
    "名探偵コナン",
    "ドラゴンボール",
    "naruto",
    "boruto",
    "bleach",
    "onepiece",
    "キングダム",
    "呪術廻戦",
    "チェンソーマン",
    "ダンダダン",
    "フリーレン",
    "ブルーロック",
    "スパイファミリー",
)
MAINSTREAM_EXCLUDE_NORMS = {
    normalize_title_key(t)
    for t in (
        "ONE PIECE",
        "チェンソーマン",
        "ダンダダン",
        "葬送のフリーレン",
        "SPY×FAMILY",
        "ブルーロック",
        "呪術廻戦",
        "鬼滅の刃",
        "進撃の巨人",
        "僕のヒーローアカデミア",
        "キングダム",
        "怪獣8号",
        "SAKAMOTO DAYS",
        "推しの子",
        "魔入りました！入間くん",
        "ヴィンランド・サガ",
        "亜人",
        "宝石の国",
    )
}

GENRE_JA: dict[str, str] = {
    "Sci-Fi": "SF",
    "Psychological": "心理",
    "Thriller": "サスペンス",
    "Mystery": "ミステリー",
    "Drama": "重厚ドラマ",
    "Action": "アクション",
    "Horror": "ホラー",
    "Fantasy": "ファンタジー",
    "Supernatural": "超常・怪異",
    "Adventure": "冒険",
    "Sports": "スポーツ",
    "Comedy": "コメディ",
    "Slice of Life": "日常",
}

PREF_HEAVY_SF_GENRES = {"Sci-Fi", "Psychological", "Thriller", "Mystery", "Horror", "Drama"}
PREF_HEAVY_SF_TAGS = {
    "Dystopian",
    "Post-Apocalyptic",
    "Cyberpunk",
    "Philosophy",
    "Tragedy",
    "Survival",
    "Time Manipulation",
    "Cosmic Horror",
    "Crime",
    "Conspiracy",
    "Dark Fantasy",
    "War",
}

# Fresh 2023-2026 rising / award-buzzing Shonen & Seinen manga pool.
# Heavily weighted toward SF, dystopia, heavy drama, psychological mystery, and dark suspense.
CURATED_MANGA_POOL: list[dict[str, Any]] = [
    # --- 青年漫画（最新注目作・SF/重厚/ミステリー中心） ---
    {
        "id": "manga_999_goushitsu",
        "title": "999号室",
        "author": "南賀なん",
        "magazine": "ビッグコミック系 / 小学館",
        "demographic": "青年",
        "genres": ["ディストピアSF", "ダーク", "重厚", "最新注目"],
        "synopsis": "国家の管理下に置かれた巨大な集合住宅を舞台に、配達員「1871号」として働く少年。魔境と化したフロアや個を失った異形たちが棲む部屋へと手紙を届けるうち、逃げ場のない世界の異様さが浮かび上がる。",
        "highlight": "『このマンガがすごい！2027』オトコ編 第1位。単行本1巻のみの刊行時点で異例の首位を獲得し、説明を排した圧倒的なディストピアSF描写が話題沸騰中の最注目作です。",
        "start_year": 2025,
        "status_label": "連載中",
        "taste_score": 10.0,
    },
    {
        "id": "manga_kaiju_kaibou",
        "title": "怪獣を解剖する",
        "author": "サイトウマド",
        "magazine": "月刊コミックビーム",
        "demographic": "青年",
        "genres": ["空想科学SF", "サスペンス", "重厚"],
        "synopsis": "超巨大怪獣の上陸による未曾有の災害から11年。被災の傷を抱えつつ怪獣学者となった本多昭は、瀬戸内海に漂着した怪獣の死骸解剖へ招集されるが、調査の果てに「本当に死んでいるのか」という不穏な疑念を抱く。",
        "highlight": "『マンガ大賞2026』ノミネート作。怪獣と戦うのではなく生物学・科学的アプローチで解体していく異色SFで、じわじわ忍び寄る不気味さとリアリティが刺さります。",
        "start_year": 2024,
        "status_label": "連載中",
        "taste_score": 9.9,
    },
    {
        "id": "manga_wavers",
        "title": "ウェイバーズ",
        "author": "山本和音",
        "magazine": "ハルタオルタ",
        "demographic": "青年",
        "genres": ["異能ミステリー", "心理戦", "サスペンス"],
        "synopsis": "雪深い山奥に秘密裏に存在する超能力者養成学校「円堂学院」。教師の変死体が発見され自死として処理されかける中、「嘘を見抜く」能力を持つ生徒・藤は殺人だと確信し、全員が能力者という密室で犯人を追う。",
        "highlight": "『このマンガがすごい！2027』オトコ編 第3位。超能力の設定を緻密な本格推理ロジックと心理戦に落とし込んだ、いま勢いのある硬派ミステリーです。",
        "start_year": 2025,
        "status_label": "連載中",
        "taste_score": 9.8,
    },
    {
        "id": "manga_suiheisen_nera",
        "title": "水平線のネラ",
        "author": "漆原友紀",
        "magazine": "月刊アフタヌーン",
        "demographic": "青年",
        "genres": ["SFファンタジー", "重厚", "神秘"],
        "synopsis": "海面上昇が続き、どこか息苦しさを抱える世界。古来より「水」に溶け込む特殊な何かを人は「ネラ」と呼んできた。海辺の町に現れた不老不死の謎を持つ少年・ナギとの出会いが、水と生命を巡る静かな物語を動かす。",
        "highlight": "『蟲師』の漆原友紀が描く最新作。静謐で少し物悲しい空気感と、SF的な世界の変容が溶け合う大人のための注目連載です。",
        "start_year": 2025,
        "status_label": "連載中",
        "taste_score": 9.7,
    },
    {
        "id": "manga_melanchokilling",
        "title": "メランコ・キリング",
        "author": "おうじ",
        "magazine": "となりのヤングジャンプ",
        "demographic": "青年",
        "genres": ["クライムサスペンス", "心理戦", "ダーク"],
        "synopsis": "犯罪組織「鴟梟」に属し、人を騙して支配することに浸っていた詐欺師・天嶺ショウゴ。新たな標的への接触は、組織への復讐を誓う一ノ瀬ナギの綿密な罠だった。死の淵でショウゴは意外な「提案」を持ちかける。",
        "highlight": "騙し合いと裏切りが交錯するとなりのヤングジャンプの注目サスペンス新連載。一筋縄ではいかない悪党同士の心理戦がスリリングです。",
        "start_year": 2025,
        "status_label": "連載中",
        "taste_score": 9.6,
    },
    {
        "id": "manga_cosmos",
        "title": "COSMOS",
        "author": "田村隆平",
        "magazine": "月刊サンデーGX",
        "demographic": "青年",
        "genres": ["SFサスペンス", "エイリアン", "アクション"],
        "synopsis": "人の嘘を「臭い」で見抜く高校生・水森楓は、地球に潜伏する外星人専門の保険会社「銀河金融保険公社（COSMOS）」の調査員・穂村燐と出会う。嘘を見抜く力を見込まれ、彼は外星人絡みの危うい事件に巻き込まれていく。",
        "highlight": "『次にくるマンガ大賞2025』第2位＆『マンガ大賞2025』ノミネート。シニカルでクールなSF世界観と、保険調査ミステリー×ハードアクションの融合が抜群の話題作です。",
        "start_year": 2023,
        "status_label": "連載中",
        "taste_score": 9.6,
    },
    {
        "id": "manga_cosmic_mimimi",
        "title": "コズミック・ミミミ",
        "author": "市川春子",
        "magazine": "月刊アフタヌーン",
        "demographic": "青年",
        "genres": ["異色SF", "最新連載", "独創"],
        "synopsis": "遠い未来、遠く離れた星を舞台に、ハピ者・ミミミと仲間たちが街をハッピーにするため奔走する異色のSFストーリー。ポップな表層の奥に、市川春子ならではの奇妙で鋭いSFセンスが光る。",
        "highlight": "『宝石の国』完結後に始まった市川春子の待望の最新連載。一見キュートながら底知れないSF的世界設計に注目が集まっています。",
        "start_year": 2026,
        "status_label": "連載中",
        "taste_score": 9.5,
    },
    {
        "id": "manga_alice_uchuu",
        "title": "ありす、宇宙までも",
        "author": "売野機子",
        "magazine": "週刊ビッグコミックスピリッツ",
        "demographic": "青年",
        "genres": ["宇宙・科学", "重厚ドラマ", "大賞受賞"],
        "synopsis": "幼少期に両親を亡くした影響で言語習得につまずき、授業についていけず孤立する「セミリンガル」の少女・朝日田ありす。孤高の天才少年・犬星類との出会いを機に、日本人初の女性宇宙船長という途方もない夢へ挑む。",
        "highlight": "『マンガ大賞2025』大賞受賞作。言語の壁と孤独という重い現実を真正面から描きつつ、知性と努力で宇宙を目指す熱量に圧倒されます。",
        "start_year": 2024,
        "status_label": "連載中",
        "taste_score": 9.4,
    },
    {
        "id": "manga_konoyo_tatakau",
        "title": "この世は戦う価値がある",
        "author": "こだまはつみ",
        "magazine": "週刊ビッグコミックスピリッツ",
        "demographic": "青年",
        "genres": ["重厚ドラマ", "社会派", "心理"],
        "synopsis": "ブラック企業でのハラスメントと恋人のモラハラに耐え、自分をすり減らし続けてきた会社員・伊東紀理。ある日届いた1通の封書をきっかけに、彼女は奪われ続けた自分の人生を取り戻すための戦いに踏み出す。",
        "highlight": "『マンガ大賞2025』ノミネート。息が詰まるほどリアルな搾取の描写から、じわじわと反撃の意志が芽生えていく重い余韻の話題作です。",
        "start_year": 2024,
        "status_label": "連載中",
        "taste_score": 9.3,
    },
    {
        "id": "manga_honnara_uruhodo",
        "title": "本なら売るほど",
        "author": "児島青",
        "magazine": "ハルタ",
        "demographic": "青年",
        "genres": ["ヒューマンドラマ", "重厚", "大賞受賞"],
        "synopsis": "古本屋「十月堂」を営むひょうひょうとした店主のもとへ、さまざまな事情を抱えた客たちが本を売り買いに訪れる。一冊の古本を介して、人生の喪失や記憶、思わぬ縁が静かに浮かび上がる。",
        "highlight": "『このマンガがすごい！2026』オトコ編1位＆『マンガ大賞2026』大賞の二冠。派手さはなくとも読後に深い余韻を残す、いま最も評価の高い青年作の一つです。",
        "start_year": 2024,
        "status_label": "連載中",
        "taste_score": 9.2,
    },
    {
        "id": "manga_kimi_to_uchuu",
        "title": "君と宇宙を歩くために",
        "author": "泥ノ田犬彦",
        "magazine": "&Sofa（講談社）",
        "demographic": "青年",
        "genres": ["重厚ドラマ", "生きづらさ", "話題作"],
        "synopsis": "勉強もバイトも続かないドロップアウト気味のヤンキー・小林の前に、変わり者として周囲から浮いている転校生・宇野が現れる。「普通」に生きることが苦手な2人が、それぞれの壁と向き合いながら歩き方を探す。",
        "highlight": "『このマンガがすごい！2025』オトコ編 第1位。発達特性や生きづらさのリアルな苦しさを丁寧にすくい上げる切実な名作です。",
        "start_year": 2023,
        "status_label": "連載中",
        "taste_score": 9.1,
    },
    {
        "id": "manga_roubou_fujii",
        "title": "路傍のフジイ",
        "author": "鍋倉夫",
        "magazine": "週刊ビッグコミックスピリッツ",
        "demographic": "青年",
        "genres": ["人間ドラマ", "社会派", "話題作"],
        "synopsis": "職場で目立たず「さえない独身中年」と見下されていた非正規社員・藤井。だが彼の私生活を少し覗いた同僚たちは、世間の価値観やマウント競争と無縁に生きる藤井の静かな強さに揺さぶられていく。",
        "highlight": "『マンガ大賞2025』ノミネート。現代人の承認欲求や虚栄心を静かにえぐり出す、口コミで評価が広がった大人の注目作です。",
        "start_year": 2023,
        "status_label": "連載中",
        "taste_score": 9.0,
    },
    # --- 少年漫画（2024〜2026年の最新注目作・SF/ダーク/サスペンス中心） ---
    {
        "id": "manga_hitona",
        "title": "ヒトナー",
        "author": "屋宜知宏",
        "magazine": "少年ジャンプ＋",
        "demographic": "少年",
        "genres": ["異星SF", "カルチャー", "最新注目"],
        "synopsis": "多様な獣人たちが暮らす最果ての星では、「ヒト（人間）」は神話にしか存在しない空想上の生物とされていた。そんな星に本物の地球人宇宙飛行士が不時着し、ヒトを熱狂的に愛する「ヒトナー」たちと社会が大きく揺れ動く。",
        "highlight": "『次にくるマンガ大賞2026』Web第2位＆『このマンガがすごい！2027』オトコ編第2位の超注目新連載。SF的な視点反転の巧みさと不穏な展開の予感が癖になります。",
        "start_year": 2026,
        "status_label": "連載中",
        "taste_score": 10.0,
    },
    {
        "id": "manga_hitokui_mansion",
        "title": "人喰いマンションと大家のメゾン",
        "author": "田中空 / あきま",
        "magazine": "少年ジャンプ＋",
        "demographic": "少年",
        "genres": ["ディストピアSF", "ダーク", "ミステリー"],
        "synopsis": "太陽の異常活動で崩壊1秒前に凍結された地球。人とモノをすべて再利用する永遠のマンションの中で、14歳の大家メゾンは、幼馴染が管理システムに「リサイクル（捕食）」された事件を機に世界のタブーへ迫る。",
        "highlight": "『マンガ大賞2026』ノミネート作。ポップな絵柄に反して「人類と資源の循環」を描く容赦ないディストピアSF設定が強烈な爪痕を残します。",
        "start_year": 2025,
        "status_label": "連載中",
        "taste_score": 9.9,
    },
    {
        "id": "manga_noisering",
        "title": "ノイズリング",
        "author": "安芸勘谷 / 翼",
        "magazine": "少年ジャンプ＋",
        "demographic": "少年",
        "genres": ["深海SF", "サスペンス", "ホラー"],
        "synopsis": "大規模隆起を伴う静岡大震災から1か月後。原因究明のため海底断層調査に同行した盲目のソナーマン・宿木八尋は、水深数千メートルの暗黒の深海で、決してあってはならない未知の領域と存在を音で捉えてしまう。",
        "highlight": "2026年秋に始まったばかりの深海SFサスペンス新連載。盲目の音響担当という視点と閉鎖空間の恐怖が噛み合う、SF好きドンピシャの注目作です。",
        "start_year": 2026,
        "status_label": "連載中",
        "taste_score": 9.9,
    },
    {
        "id": "manga_otona_taisen",
        "title": "大人大戦",
        "author": "かっぴー / 都築真佐秋",
        "magazine": "少年ジャンプ＋",
        "demographic": "少年",
        "genres": ["監視社会SF", "心理サスペンス", "話題作"],
        "synopsis": "独自の「大人憲法」を掲げて生きていた青年・浦島優太郎は事故で15年間昏睡状態に。目覚めた日本は、かつて自分が作ったルールを基にした国家公認SNS「ガーデン」が全住民を階級管理する監視社会に変貌していた。",
        "highlight": "『次にくるマンガ大賞2026』Web第4位。SNS評価スコアによるディストピア監視社会という現代的テーマを、怒涛のサスペンス展開で描く注目作です。",
        "start_year": 2025,
        "status_label": "連載中",
        "taste_score": 9.8,
    },
    {
        "id": "manga_witchriv",
        "title": "WITCHRIV",
        "author": "はくり",
        "magazine": "少年ジャンプ＋",
        "demographic": "少年",
        "genres": ["ダークファンタジー", "重厚", "サスペンス"],
        "synopsis": "魔法使いが国家によって厳しく管理・迫害される世界。正体を隠して平穏に暮らしていた少女ノナは、親友の壊れた眼鏡をこっそり魔法で直したささやかな優しさをきっかけに、魔法監視局の容赦ない追及に巻き込まれる。",
        "highlight": "第1話から希望を叩き折る容赦ない展開と重い余韻でSNSでも大きな反響を呼んだダーク注目作。理不尽な監視社会と人間の尊厳を鋭く描きます。",
        "start_year": 2025,
        "status_label": "連載中",
        "taste_score": 9.8,
    },
    {
        "id": "manga_mad",
        "title": "MAD",
        "author": "大鳥雄介",
        "magazine": "少年ジャンプ＋",
        "demographic": "少年",
        "genres": ["終末SF", "ハードサバイバル", "ダーク"],
        "synopsis": "謎のエイリアンによって人類がほぼ滅亡した荒廃世界。妹を失った青年ジョンは、生き残った人々が集う不穏なコミュニティ「ジェリコ」へと辿り着くが、そこにはエイリアン以上に狂気じみた現実が待っていた。",
        "highlight": "海外映画のような乾いた筆致と容赦のない展開で、SF・重いサバイバル漫画好きから熱狂的な支持を集めるジャンプ＋の異色注目作です。",
        "start_year": 2024,
        "status_label": "連載中",
        "taste_score": 9.7,
    },
    {
        "id": "manga_centuria",
        "title": "ケントゥリア",
        "author": "暗森透",
        "magazine": "少年ジャンプ＋",
        "demographic": "少年",
        "genres": ["ダークファンタジー", "重厚", "バトル"],
        "synopsis": "奴隷船に密航した少年ユリアンは、海の怪異の襲撃で100人の命を託され、人外の力を得る。生き残った赤子を守るため、残酷な運命と王国の脅威が待ち受ける過酷な世界を血に染まりながら生き抜く。",
        "highlight": "『次にくるマンガ大賞2025』Web第2位。圧倒的な筆圧と容赦ないダークファンタジーの重厚さで、大人向け作品好きからも高く評価されています。",
        "start_year": 2024,
        "status_label": "連載中",
        "taste_score": 9.6,
    },
    {
        "id": "manga_madanno_ichi",
        "title": "魔男のイチ",
        "author": "西修 / 宇佐崎しろ",
        "magazine": "週刊少年ジャンプ",
        "demographic": "少年",
        "genres": ["ダークファンタジー", "バトル", "大賞受賞"],
        "synopsis": "魔法が生き物として存在し、女性「魔女」だけが魔法を習得できる世界。山の狩人として育った少年イチは、魔法を脅威かつ獲物とみなす異端の感覚で、誰も成し得なかった“男の魔法使い”への道を切り開く。",
        "highlight": "『次にくるマンガ大賞2025』コミックス第1位。美麗な作画と、常識を壊す尖ったダークな世界観で勢いが止まらない最新ヒット作です。",
        "start_year": 2024,
        "status_label": "連載中",
        "taste_score": 9.4,
    },
    {
        "id": "manga_parashoppers",
        "title": "パラショッパーズ",
        "author": "福地翼",
        "magazine": "週刊少年サンデー",
        "demographic": "少年",
        "genres": ["異能サスペンス", "頭脳戦", "バトル"],
        "synopsis": "独特な視点を持つ高校生・天良木光定が偶然始めたのは、特殊な超能力を売り買いできる謎のスマホアプリだった。突如として他の能力者に襲撃された光定は、手にした能力を駆使した頭脳戦へと巻き込まれていく。",
        "highlight": "『次にくるマンガ大賞2026』コミックス第4位。『うえきの法則』の作者が仕掛ける、発想力と駆け引きが光る現代的異能バトルです。",
        "start_year": 2025,
        "status_label": "連載中",
        "taste_score": 9.3,
    },
    {
        "id": "manga_silver_mountain",
        "title": "シルバーマウンテン",
        "author": "藤田和日郎",
        "magazine": "週刊少年サンデー",
        "demographic": "少年",
        "genres": ["伝奇SF", "重厚アクション", "話題作"],
        "synopsis": "文政3年、国学者・平田篤胤の前に「未来からタイムスリップし若返った」と語る少年・銀兵衛が現れる。謎の仙境「螺界」を舞台に、武道家・銀兵衛が異形の存在と激突し武の極致を目指す伝奇巨編。",
        "highlight": "『次にくるマンガ大賞2026』コミックス第5位。藤田和日郎の圧巻の熱量と、タイムスリップ×江戸伝奇の骨太な仕掛けが話題の新連載です。",
        "start_year": 2025,
        "status_label": "連載中",
        "taste_score": 9.2,
    },
    {
        "id": "manga_rairairai",
        "title": "雷雷雷",
        "author": "ヨシアキ",
        "magazine": "裏サンデー / マンガワン",
        "demographic": "少年",
        "genres": ["SF怪獣", "ダークコメディ", "バトル"],
        "synopsis": "宇宙人との戦争終結から50年、害獣化した宇宙生物が日常を脅かす世界。借金返済のため駆除会社で働く少女スミレは、UFOに攫われた日を境に強大な怪獣の力を宿し、陰謀と戦いの渦へ引きずり込まれる。",
        "highlight": "シュールな掛け合いから一転してシリアスなSF怪獣バトルへ切り替わる中毒性で、次世代の異色ヒット候補として注目されています。",
        "start_year": 2023,
        "status_label": "連載中",
        "taste_score": 9.1,
    },
    {
        "id": "manga_someone_hertz",
        "title": "さむわんへるつ",
        "author": "ヤマノエイ",
        "magazine": "週刊少年ジャンプ",
        "demographic": "少年",
        "genres": ["青春ドラマ", "話題作", "大賞受賞"],
        "synopsis": "深夜ラジオと「言葉」を媒介に繋がる若者たちの繊細な感情や葛藤を描く、瑞々しくも少し切ない現代青春ストーリー。",
        "highlight": "『次にくるマンガ大賞2026』コミックス部門 第1位。王道バトルとは異なる静かな共感と独特の空気感で一気に注目を集めた最新作です。",
        "start_year": 2025,
        "status_label": "連載中",
        "taste_score": 9.0,
    },
]

CURATED_IDS = {m["id"] for m in CURATED_MANGA_POOL}


def _norm_compare(s: str) -> str:
    n = unicodedata.normalize("NFKC", s or "").lower()
    return normalize_title_key(n)


async def _fetch_anilist_recent_rising(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Fetch recent (2023+) rising/buzzing Japanese manga from AniList, excluding mega-classics."""
    query = """
    query {
      rising: Page(page: 1, perPage: 35) {
        media(
          type: MANGA,
          countryOfOrigin: "JP",
          status: RELEASING,
          startDate_greater: 20230000,
          averageScore_greater: 70,
          popularity_lesser: 110000,
          isAdult: false,
          sort: [TRENDING_DESC, POPULARITY_DESC]
        ) {
          id
          title { native romaji }
          status
          genres
          tags { name rank }
          averageScore
          trending
          popularity
          startDate { year }
          coverImage { extraLarge large }
          staff(perPage: 2) { edges { role node { name { native full } } } }
          siteUrl
        }
      }
      sfDarkRecent: Page(page: 1, perPage: 30) {
        media(
          type: MANGA,
          countryOfOrigin: "JP",
          startDate_greater: 20230000,
          genre_in: ["Sci-Fi", "Psychological", "Thriller", "Mystery", "Horror"],
          averageScore_greater: 72,
          popularity_lesser: 110000,
          isAdult: false,
          sort: [SCORE_DESC, POPULARITY_DESC]
        ) {
          id
          title { native romaji }
          status
          genres
          tags { name rank }
          averageScore
          trending
          popularity
          startDate { year }
          coverImage { extraLarge large }
          staff(perPage: 2) { edges { role node { name { native full } } } }
          siteUrl
        }
      }
    }
    """
    resp = await client.post(ANILIST_URL, json={"query": query}, timeout=14.0)
    resp.raise_for_status()
    data = resp.json().get("data") or {}
    merged: dict[int, dict[str, Any]] = {}
    for bucket in ("rising", "sfDarkRecent"):
        for m in (data.get(bucket) or {}).get("media") or []:
            if m.get("id"):
                merged[m["id"]] = m
    return list(merged.values())


async def _fetch_anilist_cover_for_titles(
    client: httpx.AsyncClient, titles: list[str]
) -> dict[str, dict[str, Any]]:
    """Lookup cover images & live scores for curated recent titles via AniList aliases."""
    out: dict[str, dict[str, Any]] = {}
    if not titles:
        return out

    q_parts = []
    for idx, t in enumerate(titles[:12]):
        escaped = t.replace("\\", "\\\\").replace('"', '\\"')
        q_parts.append(
            f'm{idx}: Media(search: "{escaped}", type: MANGA, countryOfOrigin: "JP", isAdult: false) {{ '
            "title { native } averageScore trending status startDate { year } "
            "coverImage { extraLarge large } siteUrl }"
        )
    query = "query { " + " ".join(q_parts) + " }"
    try:
        resp = await client.post(ANILIST_URL, json={"query": query}, timeout=14.0)
        if resp.status_code != 200:
            return out
        data = resp.json().get("data") or {}
        for idx, t in enumerate(titles[:12]):
            m = data.get(f"m{idx}")
            if not m:
                continue
            native = (m.get("title") or {}).get("native") or ""
            nt = _norm_compare(t)
            nn = _norm_compare(native)
            prefix_len = min(3, len(nt), len(nn))
            if native and prefix_len >= 2 and (nt[:prefix_len] in nn or nn[:prefix_len] in nt):
                out[t] = m
    except Exception:
        pass
    return out


async def _fetch_gbooks_cover(client: httpx.AsyncClient, title: str, author: str = "") -> str:
    """Fallback Japanese tankobon cover lookup via Google Books API for brand-new 2025-2026 manga."""
    try:
        q = f'intitle:"{title}"'
        if author:
            first_author = author.split("/")[0].strip()
            q += f" {first_author}"
        resp = await client.get(
            GBOOKS_URL,
            params={"q": q, "langRestrict": "ja", "maxResults": 4},
            timeout=7.0,
        )
        if resp.status_code != 200:
            return ""
        nt = _norm_compare(title)
        for item in resp.json().get("items") or []:
            info = item.get("volumeInfo") or {}
            cand_title = _norm_compare(info.get("title") or "")
            if not cand_title:
                continue
            # Ensure returned book genuinely matches the manga title
            if nt[: min(4, len(nt))] not in cand_title and cand_title[: min(4, len(cand_title))] not in nt:
                continue
            links = info.get("imageLinks") or {}
            thumb = links.get("thumbnail") or links.get("smallThumbnail") or ""
            if thumb:
                return thumb.replace("http://", "https://").replace("&edge=curl", "")
    except Exception:
        pass
    return ""


async def _fetch_verified_wiki_synopsis(client: httpx.AsyncClient, jp_title: str) -> str:
    """Fetch Japanese Wikipedia intro ONLY if the article title genuinely matches the manga."""
    norm_target = _norm_compare(jp_title)
    if len(norm_target) < 2:
        return ""
    try:
        sr = await client.get(
            WIKI_API_URL,
            params={
                "action": "query",
                "list": "search",
                "srsearch": f"{jp_title} 漫画",
                "format": "json",
                "srlimit": 3,
            },
            headers={"User-Agent": "NewsreApp/1.0"},
            timeout=7.0,
        )
        if sr.status_code != 200:
            return ""
        hits = (sr.json().get("query") or {}).get("search") or []
        matched_page = ""
        for h in hits:
            cand_title = h.get("title", "")
            cand_clean = cand_title.split(" (")[0].split("（")[0]
            norm_cand = _norm_compare(cand_clean)
            if norm_cand == norm_target or (
                len(norm_target) >= 5
                and (norm_cand.startswith(norm_target) or norm_target.startswith(norm_cand))
            ):
                matched_page = cand_title
                break
        if not matched_page:
            return ""

        er = await client.get(
            WIKI_API_URL,
            params={
                "action": "query",
                "prop": "extracts",
                "exintro": True,
                "explaintext": True,
                "titles": matched_page,
                "format": "json",
            },
            headers={"User-Agent": "NewsreApp/1.0"},
            timeout=7.0,
        )
        if er.status_code != 200:
            return ""
        pages = (er.json().get("query") or {}).get("pages") or {}
        for p in pages.values():
            ext = clean_text(p.get("extract") or "", 230)
            if len(ext) >= 35 and "漫画" in ext:
                return ext
    except Exception:
        pass
    return ""


def _status_to_ja(status: str | None) -> str:
    if status == "RELEASING":
        return "連載中"
    if status == "FINISHED":
        return "完結済"
    if status == "HIATUS":
        return "休載中"
    return ""


async def fetch_manga_spotlight_pool(client: httpx.AsyncClient) -> SourceFetchResult:
    """Build merged recent-rising (2023-2026) curated + live AniList Shonen & Seinen manga pool."""
    by_norm: dict[str, dict[str, Any]] = {}
    for entry in CURATED_MANGA_POOL:
        item = dict(entry)
        item.setdefault("cover_url", "")
        item.setdefault("score", 82)
        item.setdefault("trending_score", 15)
        item.setdefault("source_url", "")
        by_norm[_norm_compare(item["title"])] = item

    live_count = 0
    extra_live_candidates: list[dict[str, Any]] = []

    try:
        live_media = await _fetch_anilist_recent_rising(client)
        live_count = len(live_media)

        for m in live_media:
            native = ((m.get("title") or {}).get("native") or "").strip()
            if not native:
                continue
            norm = _norm_compare(native)
            if norm in MAINSTREAM_EXCLUDE_NORMS or any(sub in norm for sub in MAINSTREAM_EXCLUDE_SUBSTRS):
                continue
            tag_names = {t["name"] for t in (m.get("tags") or [])}
            if tag_names & EXCLUDED_DEMO_TAGS:
                continue

            cover = (m.get("coverImage") or {}).get("extraLarge") or (m.get("coverImage") or {}).get("large") or ""
            score = int(m.get("averageScore") or 0)
            trending = int(m.get("trending") or 0)
            site_url = m.get("siteUrl") or ""

            if norm in by_norm:
                cur = by_norm[norm]
                if cover:
                    cur["cover_url"] = cover
                if score:
                    cur["score"] = score
                if trending:
                    cur["trending_score"] = max(cur.get("trending_score", 0), trending)
                if site_url:
                    cur["source_url"] = site_url
                continue

            demo = "青年" if "Seinen" in tag_names else ("少年" if "Shounen" in tag_names else "")
            if not demo:
                continue
            genres_en = list(m.get("genres") or [])
            if "Ecchi" in genres_en or "Hentai" in genres_en:
                continue

            genres_set = set(genres_en)
            heavy_sf = bool(genres_set & PREF_HEAVY_SF_GENRES) or bool(tag_names & PREF_HEAVY_SF_TAGS)
            if not heavy_sf and trending < 8:
                continue

            genres_ja = [GENRE_JA[g] for g in genres_en if g in GENRE_JA][:4]
            if not genres_ja:
                genres_ja = ["注目作"]

            author = ""
            staff_edges = ((m.get("staff") or {}).get("edges")) or []
            if staff_edges:
                node = staff_edges[0].get("node") or {}
                author = ((node.get("name") or {}).get("native") or (node.get("name") or {}).get("full") or "").strip()

            start_year = int((m.get("startDate") or {}).get("year") or 0)
            taste = (
                7.6
                + (1.5 if heavy_sf else 0.0)
                + (0.5 if start_year >= 2025 else 0.0)
                + min(0.8, trending / 25.0)
            )
            extra_live_candidates.append(
                {
                    "id": f"manga_al_{m['id']}",
                    "title": native,
                    "author": author,
                    "magazine": "",
                    "demographic": demo,
                    "genres": genres_ja,
                    "synopsis": "",
                    "highlight": (
                        f"{start_year}年開始の注目{demo}連載（評価 {score}/100）。"
                        + ("SF・心理・重厚な展開が好みの人におすすめ。" if heavy_sf else "じわじわ話題を広げている最近の注目作です。")
                    ),
                    "cover_url": cover,
                    "score": score,
                    "trending_score": trending,
                    "taste_score": round(taste, 2),
                    "start_year": start_year,
                    "status_label": _status_to_ja(m.get("status")),
                    "source_url": site_url,
                }
            )
    except Exception:
        pass

    # Lookup covers for curated recent titles via AniList batches
    missing_covers = [it["title"] for it in by_norm.values() if not it.get("cover_url")]
    if missing_covers:
        for i in range(0, min(len(missing_covers), 36), 12):
            found = await _fetch_anilist_cover_for_titles(client, missing_covers[i : i + 12])
            for t, m in found.items():
                cur = by_norm.get(_norm_compare(t))
                if not cur:
                    continue
                cover = (m.get("coverImage") or {}).get("extraLarge") or (m.get("coverImage") or {}).get("large") or ""
                if cover:
                    cur["cover_url"] = cover
                if m.get("averageScore"):
                    cur["score"] = int(m["averageScore"])
                if m.get("trending"):
                    cur["trending_score"] = max(cur.get("trending_score", 0), int(m["trending"]))
                if m.get("siteUrl"):
                    cur["source_url"] = m["siteUrl"]

    # Google Books JP fallback for brand-new 2025-2026 titles not yet on AniList
    still_missing = [it for it in by_norm.values() if not it.get("cover_url")]
    for it in still_missing[:10]:
        gb_cover = await _fetch_gbooks_cover(client, it["title"], it.get("author", ""))
        if gb_cover:
            it["cover_url"] = gb_cover

    # Add up to 6 live recent AniList titles verified with Japanese Wikipedia synopsis
    extra_live_candidates.sort(key=lambda x: (x["taste_score"], x["trending_score"]), reverse=True)
    added_live = 0
    for cand in extra_live_candidates[:10]:
        if added_live >= 6:
            break
        wiki_text = await _fetch_verified_wiki_synopsis(client, cand["title"])
        if wiki_text:
            cand["synopsis"] = wiki_text
            by_norm[_norm_compare(cand["title"])] = cand
            added_live += 1

    final_pool = list(by_norm.values())
    return SourceFetchResult(
        source_id="manga_spotlight",
        category="manga",
        source_name="最近の注目漫画ピックアップ",
        status="ok",
        items=final_pool,
        message=f"2023〜2026年 少年・青年 {len(final_pool)}作品を登録（ライブ連携 {live_count}件）",
    )


def select_daily_manga(
    pool: list[dict[str, Any]],
    *,
    date_jst: str | None = None,
    count: int = 2,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Deterministically select 1 or 2 rising Shonen/Seinen works per JST date."""
    valid = [m for m in pool if m.get("demographic") in ("少年", "青年") and m.get("synopsis")]
    if not valid:
        return []

    target_date = date_jst or today_jst_str()
    try:
        base_dt = datetime.strptime(target_date, "%Y-%m-%d").replace(tzinfo=JST)
        day_index = (base_dt - datetime(2026, 1, 1, tzinfo=JST)).days
    except Exception:
        day_index = int(hashlib.sha256(target_date.encode()).hexdigest()[:8], 16) % 365

    idx_seed = day_index + max(0, int(offset))
    count = max(1, min(2, int(count)))

    seinen = [m for m in valid if m["demographic"] == "青年"]
    shonen = [m for m in valid if m["demographic"] == "少年"]

    # Put newest top-taste works (2025-2026 SF/heavy/award winners) first in the rotation cycle
    def rotated_order(lst: list[dict[str, Any]], salt: str) -> list[dict[str, Any]]:
        if not lst:
            return []
        return sorted(
            lst,
            key=lambda m: (
                0 if float(m.get("taste_score", 0.0)) >= 9.6 else 1,
                0 if m.get("cover_url") else 1,
                hashlib.sha256(f"{salt}:{m['id']}".encode()).hexdigest(),
            ),
        )

    seinen_ord = rotated_order(seinen, "rising-seinen-v2")
    shonen_ord = rotated_order(shonen, "rising-shonen-v2")
    all_ord = rotated_order(valid, "rising-all-v2")

    picks: list[dict[str, Any]] = []
    if count == 1:
        primary = seinen_ord if (idx_seed % 2 == 0 and seinen_ord) else (shonen_ord or all_ord)
        picks.append(primary[idx_seed % len(primary)])
    else:
        if seinen_ord and shonen_ord:
            picks.append(seinen_ord[idx_seed % len(seinen_ord)])
            picks.append(shonen_ord[(idx_seed * 3 + 1) % len(shonen_ord)])
        else:
            for k in range(min(2, len(all_ord))):
                picks.append(all_ord[(idx_seed * 2 + k) % len(all_ord)])

    return picks
