# XBalanseBot/app/services/economy_landing.py
"""
Публичный интерактивный веб-лендинг игровой экономики Орфов (Ӫ) и Игромаркета.
Создан специально для участников сообщества (переход из /help):
максимум наглядности, человеческий язык без технического жаргона и лёгкие интерактивные примеры.
Доступен на хостинге бота по адресам:
- GET /igromarket
- GET /economy
"""

import logging
from aiohttp import web
from app.database import db

logger = logging.getLogger(__name__)


def render_economy_landing_html(
    bot_username: str = "",
    demurrage_rate: str = "1",
    welcome_bonus: str = "1500",
) -> str:
    """Рендерит дружелюбную, визуально чистую HTML5-страницу об экономике Орфов для участников клуба."""
    clean_bot = (bot_username or "").lstrip("@").strip()
    bot_url = f"https://t.me/{clean_bot}" if clean_bot else "#"
    bot_label = f"@{clean_bot}" if clean_bot else "Telegram-бот"

    safe_bonus = int(float(welcome_bonus)) if str(welcome_bonus).replace(".", "", 1).isdigit() else 1500
    safe_rate = float(demurrage_rate) if str(demurrage_rate).replace(".", "", 1).isdigit() else 1.0
    rate_str = f"{safe_rate:g}"

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Как устроены Орфы (Ӫ) и Игромаркет — Гид для участников</title>
    <meta name="description" content="Простое и наглядное объяснение экономики нашего сообщества: как обмениваться опытом без бартера, зачем нужен ночной 1% в общую копилку и как получать бонусы.">
    <style>
        :root {{
            --bg-page: #070b14;
            --bg-card: #111827;
            --bg-soft: #1a2336;
            --border: #243049;
            --border-highlight: rgba(16, 185, 129, 0.45);
            --text-primary: #f8fafc;
            --text-secondary: #cbd5e1;
            --text-muted: #94a3b8;
            --emerald: #10b981;
            --emerald-bg: rgba(16, 185, 129, 0.14);
            --amber: #f59e0b;
            --amber-bg: rgba(245, 158, 11, 0.14);
            --cyan: #38bdf8;
            --cyan-bg: rgba(56, 189, 248, 0.14);
            --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, Helvetica, Arial, sans-serif;
        }}
        * {{
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }}
        html {{
            scroll-behavior: smooth;
        }}
        body {{
            background-color: var(--bg-page);
            color: var(--text-primary);
            font-family: var(--font-sans);
            font-size: 16px;
            line-height: 1.65;
            -webkit-font-smoothing: antialiased;
        }}
        a {{
            color: inherit;
            text-decoration: none;
        }}
        .container {{
            max-width: 960px;
            margin: 0 auto;
            padding: 0 20px;
        }}

        /* Top Bar */
        .topbar {{
            position: sticky;
            top: 0;
            z-index: 40;
            background: rgba(7, 11, 20, 0.9);
            backdrop-filter: blur(12px);
            border-bottom: 1px solid var(--border);
        }}
        .topbar-inner {{
            height: 68px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 16px;
        }}
        .brand {{
            display: flex;
            align-items: center;
            gap: 12px;
            font-weight: 800;
            font-size: 18px;
        }}
        .orf-badge {{
            width: 38px;
            height: 38px;
            border-radius: 12px;
            background: var(--emerald-bg);
            border: 1px solid var(--border-highlight);
            color: #34d399;
            font-weight: 800;
            font-size: 19px;
            display: flex;
            align-items: center;
            justify-content: center;
        }}
        .nav-menu {{
            display: flex;
            align-items: center;
            gap: 24px;
            font-size: 14px;
            font-weight: 500;
            color: var(--text-muted);
        }}
        .nav-menu a:hover {{
            color: var(--text-primary);
        }}
        .cta-btn {{
            display: inline-flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            padding: 10px 18px;
            border-radius: 12px;
            background: var(--emerald);
            color: #022c22;
            font-weight: 700;
            font-size: 14px;
            transition: transform 0.15s ease, opacity 0.15s ease;
            white-space: nowrap;
        }}
        .cta-btn:hover {{
            opacity: 0.94;
            transform: translateY(-1px);
        }}

        /* Hero */
        .hero {{
            padding: 48px 0 24px;
            text-align: center;
        }}
        .hero h1 {{
            font-size: clamp(28px, 4.5vw, 42px);
            font-weight: 800;
            letter-spacing: -0.025em;
            line-height: 1.2;
            max-width: 780px;
            margin: 0 auto 16px;
        }}
        .hero p {{
            font-size: clamp(16px, 2vw, 19px);
            color: var(--text-secondary);
            max-width: 680px;
            margin: 0 auto;
        }}

        /* Cards & Sections */
        .section {{
            margin-top: 36px;
        }}
        .card {{
            background: var(--bg-card);
            border: 1px solid var(--border);
            border-radius: 24px;
            padding: 32px;
        }}
        .section-title {{
            font-size: clamp(22px, 3vw, 28px);
            font-weight: 800;
            letter-spacing: -0.02em;
            line-height: 1.25;
            margin-bottom: 10px;
        }}
        .section-subtitle {{
            font-size: 16px;
            color: var(--text-secondary);
            margin-bottom: 24px;
        }}

        /* 3 Simple Pillars */
        .pillars-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
            gap: 20px;
        }}
        .pillar-card {{
            background: var(--bg-card);
            border: 1px solid var(--border);
            border-radius: 22px;
            padding: 26px;
            display: flex;
            flex-direction: column;
            gap: 12px;
        }}
        .pillar-icon {{
            width: 48px;
            height: 48px;
            border-radius: 14px;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 24px;
        }}
        .pillar-card h3 {{
            font-size: 19px;
            font-weight: 700;
        }}
        .pillar-card p {{
            font-size: 15px;
            color: var(--text-secondary);
            line-height: 1.6;
        }}

        /* Interactive Story: 3 People Chain */
        .story-header {{
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 16px;
            margin-bottom: 24px;
        }}
        .story-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 16px;
        }}
        .person-card {{
            background: var(--bg-soft);
            border: 2px solid var(--border);
            border-radius: 18px;
            padding: 20px;
            cursor: pointer;
            transition: all 0.2s ease;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            gap: 14px;
        }}
        .person-card.active {{
            border-color: var(--emerald);
            background: rgba(16, 185, 129, 0.1);
            transform: translateY(-2px);
        }}
        .person-top {{
            display: flex;
            align-items: center;
            gap: 12px;
        }}
        .avatar {{
            width: 42px;
            height: 42px;
            border-radius: 50%;
            background: var(--bg-card);
            border: 1px solid var(--border);
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 20px;
            flex-shrink: 0;
        }}
        .person-name {{
            font-weight: 700;
            font-size: 16px;
        }}
        .person-role {{
            font-size: 13px;
            color: var(--text-muted);
        }}
        .person-desc {{
            font-size: 14.5px;
            color: var(--text-secondary);
        }}
        .person-badge {{
            font-weight: 700;
            font-size: 14px;
            color: #34d399;
            padding-top: 10px;
            border-top: 1px solid rgba(255, 255, 255, 0.08);
        }}
        .story-banner {{
            margin-top: 20px;
            padding: 18px 22px;
            border-radius: 16px;
            background: var(--bg-soft);
            border: 1px solid var(--border-highlight);
            font-size: 16px;
            color: var(--text-primary);
            display: flex;
            align-items: center;
            justify-content: space-between;
            flex-wrap: wrap;
            gap: 12px;
        }}

        /* Interactive Buttons */
        .btn {{
            cursor: pointer;
            padding: 12px 20px;
            border-radius: 14px;
            border: 1px solid var(--border);
            background: var(--bg-soft);
            color: var(--text-primary);
            font-size: 15px;
            font-weight: 600;
            font-family: var(--font-sans);
            transition: all 0.15s ease;
        }}
        .btn:hover {{
            background: #243049;
        }}
        .btn-emerald {{
            background: var(--emerald);
            border-color: var(--emerald);
            color: #022c22;
            font-weight: 700;
        }}
        .btn-emerald:hover {{
            background: #34d399;
        }}

        /* Personal Style Selector (3 Personas) */
        .persona-tabs {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
            gap: 12px;
            margin-bottom: 24px;
        }}
        .persona-tab {{
            cursor: pointer;
            padding: 18px;
            border-radius: 16px;
            border: 2px solid var(--border);
            background: var(--bg-soft);
            text-align: left;
            color: var(--text-primary);
            font-family: var(--font-sans);
            transition: all 0.18s ease;
        }}
        .persona-tab:hover {{
            border-color: #3b4d71;
        }}
        .persona-tab.active {{
            border-color: var(--emerald);
            background: var(--emerald-bg);
        }}
        .persona-tab-title {{
            font-size: 16px;
            font-weight: 700;
            margin-bottom: 4px;
            display: flex;
            align-items: center;
            gap: 8px;
        }}
        .persona-tab-sub {{
            font-size: 13.5px;
            color: var(--text-muted);
        }}
        .persona-result {{
            background: var(--bg-soft);
            border: 1px solid var(--border);
            border-radius: 20px;
            padding: 26px;
            display: grid;
            grid-template-columns: 1.3fr 1fr;
            gap: 24px;
            align-items: center;
        }}
        .result-highlight {{
            background: var(--bg-card);
            border: 1px solid var(--border-highlight);
            border-radius: 18px;
            padding: 22px;
            text-align: center;
        }}
        .result-big {{
            font-size: 36px;
            font-weight: 800;
            color: #34d399;
            line-height: 1.15;
            margin: 8px 0;
        }}

        /* Circle of Orfs (3 Buckets Sandbox) */
        .buckets-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
            gap: 16px;
            margin-top: 20px;
        }}
        .bucket-card {{
            background: var(--bg-soft);
            border: 1px solid var(--border);
            border-radius: 18px;
            padding: 22px;
        }}
        .bucket-val {{
            font-size: 30px;
            font-weight: 800;
            margin: 8px 0;
        }}
        .sandbox-actions {{
            display: flex;
            flex-wrap: wrap;
            gap: 10px;
            margin: 20px 0 16px;
        }}
        .live-toast {{
            background: rgba(16, 185, 129, 0.12);
            border: 1px solid var(--border-highlight);
            border-radius: 14px;
            padding: 16px 20px;
            font-size: 15.5px;
            color: #ecfdf5;
        }}

        /* Organizer Spoiler */
        details.organizer-box {{
            margin-top: 36px;
            background: var(--bg-card);
            border: 1px solid var(--border);
            border-radius: 20px;
            padding: 20px 28px;
        }}
        details.organizer-box summary {{
            cursor: pointer;
            font-weight: 700;
            font-size: 16px;
            color: var(--text-secondary);
            list-style: none;
            display: flex;
            align-items: center;
            justify-content: space-between;
        }}
        details.organizer-box summary::-webkit-details-marker {{
            display: none;
        }}

        footer {{
            margin-top: 56px;
            padding: 32px 0 48px;
            border-top: 1px solid var(--border);
            text-align: center;
            color: var(--text-muted);
            font-size: 13.5px;
        }}

        @media (max-width: 720px) {{
            .card {{
                padding: 22px 18px;
            }}
            .nav-menu {{
                display: none;
            }}
            .persona-result {{
                grid-template-columns: 1fr;
            }}
        }}
    </style>
</head>
<body>
    <!-- Sticky Header -->
    <header class="topbar">
        <div class="container topbar-inner">
            <a href="#top" class="brand">
                <span class="orf-badge">Ӫ</span>
                <span>Орфы и Игромаркет</span>
            </a>
            <nav class="nav-menu">
                <a href="#why">В чём суть</a>
                <a href="#story">Как это работает</a>
                <a href="#for-me">Моя выгода</a>
                <a href="#circle">Круговорот орфов</a>
            </nav>
            <a href="{bot_url}" target="_blank" rel="noopener" class="cta-btn">Открыть {bot_label}</a>
        </div>
    </header>

    <main id="top" class="container">
        <!-- 1. HERO -->
        <section class="hero">
            <h1>Орфы (Ӫ) — валюта живого обмена опытом внутри нашего сообщества</h1>
            <p>
                Здесь делятся практиками, благодарят друг друга за пользу и ходят на клубные эфиры — легко, без комиссии и без поиска прямого бартера.
            </p>
        </section>

        <!-- 2. THREE SIMPLE IDEAS (10-second clarity) -->
        <section id="why" class="pillars-grid">
            <div class="pillar-card">
                <div class="pillar-icon" style="background:var(--emerald-bg); color:#34d399;">🤝</div>
                <h3>Обмен без поиска пары</h3>
                <p>
                    В обычном бартере нужно искать человека, которому нужна ваша практика именно тогда, когда вам нужна его. С орфами всё проще: вы помогаете одному участнику, а тратите полученные орфы у любого другого или на встречах клуба.
                </p>
            </div>

            <div class="pillar-card">
                <div class="pillar-icon" style="background:var(--cyan-bg); color:#38bdf8;">🌊</div>
                <h3>Переводы — 0%, простой — {rate_str}% в день</h3>
                <p>
                    Любые переводы и благодарности между участниками бесплатны. Но если орфы просто лежат без дела, каждую ночь с них удерживается <b>{rate_str}%</b> за простой (демерредж) — чтобы валюта двигалась и помогала людям, а не копилась мёртвым грузом.
                </p>
            </div>

            <div class="pillar-card">
                <div class="pillar-icon" style="background:var(--amber-bg); color:#fbbf24;">🍯</div>
                <h3>Ничего не сгорает зря</h3>
                <p>
                    Удержанный за простой {rate_str}% не исчезает: он переходит в <b>Общую копилку клуба</b>. Оттуда эти орфы каждый день возвращаются бонусами тем, кто пишет содержательные посты, отчёты и поддерживает жизнь сообщества.
                </p>
            </div>
        </section>

        <!-- 3. INTERACTIVE STORY: HOW 500 ORFS HELP 3 PEOPLE -->
        <section id="story" class="section card">
            <div class="story-header">
                <div>
                    <h2 class="section-title">Как 500 Ӫ помогают сразу троим людям</h2>
                    <p class="section-subtitle" style="margin-bottom:0;">
                        Нажмите кнопку справа или кликайте по карточкам героев, чтобы увидеть цепочку нелинейного обмена:
                    </p>
                </div>
                <button type="button" class="btn btn-emerald" onclick="advanceStory()">▶ Следующий шаг истории</button>
            </div>

            <div class="story-grid">
                <div class="person-card active" id="storyCard0" onclick="selectStory(0)">
                    <div>
                        <div class="person-top">
                            <div class="avatar">👩🏼</div>
                            <div>
                                <div class="person-name">1. Анна</div>
                                <div class="person-role">Новичок в клубе</div>
                            </div>
                        </div>
                        <p class="person-desc" style="margin-top:12px;">
                            Анна вступает в сообщество и сразу получает на свой баланс стартовые <b>{safe_bonus} Ӫ</b>.
                        </p>
                    </div>
                    <div class="person-badge">На счету Анны: {safe_bonus} Ӫ</div>
                </div>

                <div class="person-card" id="storyCard1" onclick="selectStory(1)">
                    <div>
                        <div class="person-top">
                            <div class="avatar">🧔🏻‍♂️</div>
                            <div>
                                <div class="person-name">2. Борис</div>
                                <div class="person-role">Мастер телесных практик</div>
                            </div>
                        </div>
                        <p class="person-desc" style="margin-top:12px;">
                            Анна покупает у Бориса практику на Игромаркете за <b>500 Ӫ</b>. Борису не нужно ничего брать у Анны взамен.
                        </p>
                    </div>
                    <div class="person-badge" style="color:#38bdf8;">Борис получил +500 Ӫ</div>
                </div>

                <div class="person-card" id="storyCard2" onclick="selectStory(2)">
                    <div>
                        <div class="person-top">
                            <div class="avatar">👩🏻‍💼</div>
                            <div>
                                <div class="person-name">3. Виктория</div>
                                <div class="person-role">Коуч и консультант</div>
                            </div>
                        </div>
                        <p class="person-desc" style="margin-top:12px;">
                            Борис переводит эти <b>500 Ӫ</b> Виктории за личную сессию. Одни и те же 500 Ӫ уже помогли двоим людям!
                        </p>
                    </div>
                    <div class="person-badge" style="color:#fbbf24;">Виктория получила +500 Ӫ</div>
                </div>

                <div class="person-card" id="storyCard3" onclick="selectStory(3)">
                    <div>
                        <div class="person-top">
                            <div class="avatar">🎙</div>
                            <div>
                                <div class="person-name">4. Клубный эфир</div>
                                <div class="person-role">Встреча сообщества</div>
                            </div>
                        </div>
                        <p class="person-desc" style="margin-top:12px;">
                            Виктория идёт на субботний эфир клуба за <b>500 Ӫ</b>. Круг замкнулся, а три человека получили реальную пользу.
                        </p>
                    </div>
                    <div class="person-badge" style="color:#34d399;">Пользы создано на 1 500 Ӫ</div>
                </div>
            </div>

            <div class="story-banner">
                <span id="storyCaption">
                    <b>Шаг 1 из 4:</b> Анна пришла в клуб и получила стартовые {safe_bonus} Ӫ — она может сразу записаться на практику к любому участнику.
                </span>
            </div>
        </section>

        <!-- 4. HOW DOES IT AFFECT ME? (3 Simple Personas) -->
        <section id="for-me" class="section card">
            <h2 class="section-title">А как это работает лично для меня?</h2>
            <p class="section-subtitle">
                Выберите свой ритм участия в клубе и посмотрите, что происходит с вашим балансом на примере 8-недельной программы:
            </p>

            <div class="persona-tabs">
                <button type="button" class="persona-tab active" id="pTab0" onclick="selectPersona(0)">
                    <div class="persona-tab-title">🛋 Спокойно учусь</div>
                    <div class="persona-tab-sub">Просто хожу на эфиры и практики, ничего не продаю</div>
                </button>
                <button type="button" class="persona-tab" id="pTab1" onclick="selectPersona(1)">
                    <div class="persona-tab-title">✍️ Делюсь отчётами</div>
                    <div class="persona-tab-sub">Пишу посты с хэштегами по итогам практик</div>
                </button>
                <button type="button" class="persona-tab" id="pTab2" onclick="selectPersona(2)">
                    <div class="persona-tab-title">🚀 Обмениваюсь опытом</div>
                    <div class="persona-tab-sub">Провожу 1 свою практику в неделю для участников</div>
                </button>
            </div>

            <div class="persona-result">
                <div style="display:flex; flex-direction:column; gap:14px;">
                    <h3 style="font-size:21px; font-weight:800;" id="pTitle">
                        Стартового пакета спокойно хватает на все встречи курса
                    </h3>
                    <p style="font-size:15.5px; color:var(--text-secondary);" id="pDesc">
                        Стоимость программ в клубе изначально рассчитана с запасом на ежедневный {rate_str}%. Даже если вы не проводите своих консультаций и не пишете постов, вашего стартового баланса хватит от первой до последней недели.
                    </p>
                    <div style="padding:14px 18px; border-radius:14px; background:var(--bg-card); border:1px solid var(--border); font-size:14.5px; color:var(--text-secondary);" id="pTip">
                        💡 <b>Страховка на крайний случай:</b> если на самой последней встрече вам немного не хватит орфов, в боте есть кнопка <b>«💳 Взять кредит доверия»</b> — она позволит один раз оплатить эфир в минус и сразу получить ссылку.
                    </div>
                </div>

                <div class="result-highlight">
                    <div style="font-size:13.5px; color:var(--text-muted);" id="pMetricLabel">Доступно встреч программы</div>
                    <div class="result-big" id="pMetricVal">100% эфиров</div>
                    <div style="font-size:14px; color:var(--text-secondary);" id="pMetricSub">
                        Хватает на все 8 недель без доплат и обязательных обменов
                    </div>
                </div>
            </div>
        </section>

        <!-- 5. INTERACTIVE CIRCLE OF ORFS (Where does the 1% go?) -->
        <section id="circle" class="section card">
            <div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px;">
                <div>
                    <h2 class="section-title">Попробуйте сами: круговорот орфов в клубе</h2>
                    <p class="section-subtitle" style="margin-bottom:0;">
                        Нажимайте на события из жизни сообщества и смотрите, как орфы перетекают между участниками и Общей копилкой:
                    </p>
                </div>
                <button type="button" class="btn" onclick="simCircle('reset')" style="font-size:13.5px; padding:8px 14px;">↺ Сбросить</button>
            </div>

            <div class="sandbox-actions">
                <button type="button" class="btn" onclick="simCircle('night')">🌙 Наступила ночь ({rate_str}% со спящих кошельков → в Копилку)</button>
                <button type="button" class="btn" onclick="simCircle('post')">✍️ Участник написал отчёт (+100 Ӫ из Копилки)</button>
                <button type="button" class="btn" onclick="simCircle('practice')">🤝 Сделка на Игромаркете (500 Ӫ от участника к участнику)</button>
                <button type="button" class="btn btn-emerald" onclick="simCircle('stream')">🎙 Запись на клубный эфир (600 Ӫ)</button>
            </div>

            <div class="live-toast" id="circleToast">
                👆 Нажмите любую кнопку выше — например, <b>«Наступила ночь»</b>, чтобы увидеть, куда уходит ночной {rate_str}% за простой.
            </div>

            <div class="buckets-grid">
                <div class="bucket-card">
                    <div style="font-size:14px; color:#38bdf8; font-weight:600;">👛 Кошельки участников</div>
                    <div class="bucket-val" style="color:#38bdf8;" id="bUsers">4 100 Ӫ</div>
                    <p style="font-size:14px; color:var(--text-muted);">
                        Орфы на руках у людей. Когда вы покупаете практику у другого участника, общая сумма здесь не меняется — орфы просто переходят из рук в руки.
                    </p>
                </div>

                <div class="bucket-card">
                    <div style="font-size:14px; color:#34d399; font-weight:600;">🍯 Общая копилка клуба</div>
                    <div class="bucket-val" style="color:#34d399;" id="bFund">400 Ӫ</div>
                    <p style="font-size:14px; color:var(--text-muted);">
                        Сюда каждую ночь стекается {rate_str}% со спящих балансов, а днём отсюда автоматически выплачиваются бонусы авторам полезных постов.
                    </p>
                </div>

                <div class="bucket-card">
                    <div style="font-size:14px; color:#fbbf24; font-weight:600;">⚡ Польза и обмен опытом</div>
                    <div class="bucket-val" style="color:#fbbf24;" id="bBenefit">3 200 Ӫ</div>
                    <p style="font-size:14px; color:var(--text-muted);">
                        На какую сумму участники уже провели друг другу практик, консультаций и клубных встреч.
                    </p>
                </div>
            </div>
        </section>

        <!-- 6. THREE SIMPLE STEPS TO START IN THE BOT -->
        <section class="section card" style="text-align:center;">
            <h2 class="section-title">Три простых действия в нашем боте</h2>
            <p class="section-subtitle">
                Никаких сложных команд учить не нужно — всё основное работает по кнопкам:
            </p>

            <div class="pillars-grid" style="text-align:left; margin-bottom:28px;">
                <div class="bucket-card">
                    <div style="font-size:22px; margin-bottom:8px;">💝</div>
                    <h3 style="font-size:17px; margin-bottom:6px;">Поблагодарить за пост</h3>
                    <p style="font-size:14.5px; color:var(--text-secondary);">
                        Понравился чей-то разбор или инсайт в группе? Нажмите кнопку <b>«💝 Поблагодарить Ӫ»</b> прямо под постом автора.
                    </p>
                </div>
                <div class="bucket-card">
                    <div style="font-size:22px; margin-bottom:8px;">🛍</div>
                    <h3 style="font-size:17px; margin-bottom:6px;">Выставить свою практику</h3>
                    <p style="font-size:14.5px; color:var(--text-secondary);">
                        Откройте в боте <b>«🏠 Главное меню» → «Игромаркет»</b> и за минуту опубликуйте свою консультацию, разбор или услугу.
                    </p>
                </div>
                <div class="bucket-card">
                    <div style="font-size:22px; margin-bottom:8px;">📅</div>
                    <h3 style="font-size:17px; margin-bottom:6px;">Записаться на встречу</h3>
                    <p style="font-size:14.5px; color:var(--text-secondary);">
                        В разделе <b>«События»</b> выберите интересный эфир или практику — бот сам пришлёт напоминание и ссылку перед началом.
                    </p>
                </div>
            </div>

            <a href="{bot_url}" target="_blank" rel="noopener" class="cta-btn" style="font-size:16px; padding:14px 28px;">
                Перейти в {bot_label}
            </a>
        </section>

        <!-- 7. COLLAPSIBLE CALCULATOR FOR COURSE ORGANIZERS -->
        <details class="organizer-box">
            <summary>
                <span>🧮 Калькулятор расчёта курса для организаторов и ведущих Лабораторий</span>
                <span style="color:#34d399; font-size:14px;">Развернуть ▾</span>
            </summary>
            <div style="margin-top:20px; padding-top:20px; border-top:1px solid var(--border); display:grid; grid-template-columns:repeat(auto-fit, minmax(280px, 1fr)); gap:20px;">
                <div>
                    <p style="font-size:14px; color:var(--text-secondary); margin-bottom:12px;">
                        Быстрый расчёт стартового баланса для 100% пассивного участника по дням недели (по умолчанию: 4 эфира по Сб, 8 практик по Пн, 2 интервизии по Чт):
                    </p>
                    <div id="orgRows" style="display:flex; flex-direction:column; gap:8px;"></div>
                    <div style="display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-top:12px;">
                        <label style="font-size:13px; color:var(--text-muted);">
                            Демерредж (% в день):
                            <input type="number" id="orgRate" value="{rate_str}" min="0" max="5" step="0.1" oninput="calcOrg()" style="width:100%; margin-top:4px; padding:8px; border-radius:8px; background:var(--bg-page); border:1px solid var(--border); color:#fff;">
                        </label>
                        <label style="font-size:13px; color:var(--text-muted);">
                            Длительность (недель):
                            <input type="number" id="orgWeeks" value="8" min="1" max="24" step="1" oninput="calcOrg()" style="width:100%; margin-top:4px; padding:8px; border-radius:8px; background:var(--bg-page); border:1px solid var(--border); color:#fff;">
                        </label>
                    </div>
                </div>
                <div class="result-highlight" style="display:flex; flex-direction:column; justify-content:center;">
                    <div style="font-size:13px; color:var(--text-muted);">Нужно орфов на старте (100% пассивный участник):</div>
                    <div class="result-big" id="orgReqOrfs">13 923 Ӫ</div>
                    <div style="font-size:13.5px; color:var(--text-secondary);" id="orgBreakdown">
                        Номинал встреч: 10 000 Ӫ · Демерредж в копилку за 8 нед.: +3 923 Ӫ
                    </div>
                </div>
            </div>
        </details>
    </main>

    <footer>
        <div class="container">
            <p>Орфы (Ӫ) — условная игровая единица учёта внутри сообщества для поддержания баланса и обмена опытом (не является платёжным средством или ЦФА).</p>
        </div>
    </footer>

    <script>
        // 1. Story Stepper
        const storyCaptions = [
            "<b>Шаг 1 из 4:</b> Анна пришла в клуб и получила стартовые {safe_bonus} Ӫ — она может сразу записаться на практику к любому участнику.",
            "<b>Шаг 2 из 4:</b> Анна перевела 500 Ӫ Борису за телесную практику. Борису не нужно искать, что взять у Анны взамен — он получил универсальные орфы.",
            "<b>Шаг 3 из 4:</b> Борис потратил полученные 500 Ӫ на консультацию у Виктории. Одни и те же 500 Ӫ уже помогли двум участникам клуба!",
            "<b>Шаг 4 из 4:</b> Виктория записалась за 500 Ӫ на клубный эфир. Все трое получили нужный им опыт без единого прямого бартера!"
        ];
        let storyIdx = 0;
        function selectStory(idx) {{
            storyIdx = idx;
            for (let i = 0; i < 4; i++) {{
                const c = document.getElementById('storyCard' + i);
                if (c) c.className = 'person-card' + (i === idx ? ' active' : '');
            }}
            document.getElementById('storyCaption').innerHTML = storyCaptions[idx];
        }}
        function advanceStory() {{
            selectStory((storyIdx + 1) % 4);
        }}

        // 2. Personal Benefit Selector (3 Personas)
        const personas = [
            {{
                title: "Стартового пакета спокойно хватает на все встречи курса",
                desc: "Стоимость программ в клубе изначально рассчитана с запасом на ежедневный {rate_str}%. Даже если вы не проводите своих консультаций и не пишете постов, вашего стартового баланса хватит от первой до последней недели.",
                tip: "💡 <b>Страховка на крайний случай:</b> если на самой последней встрече вам немного не хватит орфов, в боте есть кнопка <b>«💳 Взять кредит доверия»</b> — она позволит один раз оплатить эфир в минус и сразу получить ссылку.",
                label: "Доступно встреч программы",
                val: "100% эфиров",
                sub: "Хватает на все 8 недель без доплат и обязательных обменов"
            }},
            {{
                title: "Вы возвращаете себе ночной 1% бонусами из Общей копилки",
                desc: "За каждый содержательный отчёт или пост с хэштегом после практики бот автоматически начисляет вам орфы из Общей копилки клуба. Так чужой простой превращается в вашу поддержку.",
                tip: "💡 <b>Приятный бонус:</b> под любым вашим полезным постом с тегом <b>#донат</b> появляется кнопка «💝 Поблагодарить Ӫ», через которую другие участники могут отправить вам орфы в один клик.",
                label: "Останется в запасе к концу курса",
                val: "+1 200 Ӫ",
                sub: "Все встречи пройдены + остался запас орфов на будущее"
            }},
            {{
                title: "Вы полностью окупаете участие и зарабатываете на новые программы",
                desc: "Выставив свою консультацию, разбор или практику на Игромаркете всего за 500 Ӫ и проводя по одной встрече в неделю, вы получаете приток орфов, который с лихвой перекрывает любые списания.",
                tip: "💡 <b>Сила нелинейного обмена:</b> к вам приходят участники со всего клуба, а заработанные орфы вы тратите на свои любимые эфиры и практики других мастеров.",
                label: "Чистый плюс к концу курса",
                val: "+3 500 Ӫ",
                sub: "Все 14 встреч курса оплачены + 3 500 Ӫ заработано сверху"
            }}
        ];
        function selectPersona(idx) {{
            for (let i = 0; i < 3; i++) {{
                const t = document.getElementById('pTab' + i);
                if (t) t.className = 'persona-tab' + (i === idx ? ' active' : '');
            }}
            const p = personas[idx];
            document.getElementById('pTitle').textContent = p.title;
            document.getElementById('pDesc').textContent = p.desc;
            document.getElementById('pTip').innerHTML = p.tip;
            document.getElementById('pMetricLabel').textContent = p.label;
            document.getElementById('pMetricVal').textContent = p.val;
            document.getElementById('pMetricSub').textContent = p.sub;
        }}

        // 3. Circle of Orfs Sandbox
        const RATE = {safe_rate};
        let circle = {{ users: 4100, fund: 400, benefit: 3200 }};
        function fmt(n) {{ return Math.round(n).toLocaleString('ru-RU'); }}
        function simCircle(act) {{
            let msg = "";
            if (act === 'reset') {{
                circle = {{ users: 4100, fund: 400, benefit: 3200 }};
                msg = "🔄 Значения сброшены к начальному примеру.";
            }} else if (act === 'night') {{
                const cut = circle.users > 0 ? Math.min(circle.users, Math.max(1, Math.round(circle.users * (RATE / 100)))) : 0;
                circle.users -= cut;
                circle.fund += cut;
                msg = "🌙 <b>Наступила ночь:</b> " + fmt(cut) + " Ӫ (" + RATE + "% со спящих кошельков) перешли в <b>Общую копилку клуба</b>. Они не сгорели — завтра они достанутся авторам полезных постов!";
            }} else if (act === 'post') {{
                const bonus = 100;
                const fromFund = Math.min(circle.fund, bonus);
                circle.fund -= fromFund;
                circle.users += bonus;
                msg = "✍️ <b>Полезный отчёт в чате:</b> участник поделился инсайтами после практики и получил <b>+100 Ӫ</b> из Общей копилки!";
            }} else if (act === 'practice') {{
                circle.benefit += 500;
                msg = "🤝 <b>Обмен на Игромаркете:</b> один участник провёл практику для другого за <b>500 Ӫ</b> (комиссия 0%). Общая польза в клубе выросла на +500 Ӫ!";
            }} else if (act === 'stream') {{
                const fee = Math.min(circle.users, 600);
                circle.users -= fee;
                circle.benefit += fee;
                msg = "🎙 <b>Клубный эфир:</b> участники записались на встречу за <b>" + fmt(fee) + " Ӫ</b> и получили ссылку на эфир.";
            }}
            document.getElementById('bUsers').textContent = fmt(circle.users) + " Ӫ";
            document.getElementById('bFund').textContent = fmt(circle.fund) + " Ӫ";
            document.getElementById('bBenefit').textContent = fmt(circle.benefit) + " Ӫ";
            document.getElementById('circleToast').innerHTML = msg;
        }}

        // 4. Compact Organizer Course Calculator (inside <details>)
        let orgItems = [
            {{ name: 'Эфиры (Сб)', count: 4, cost: 1000, wd: 6 }},
            {{ name: 'Практики (Пн)', count: 8, cost: 500, wd: 1 }},
            {{ name: 'Интервизии (Чт)', count: 2, cost: 1000, wd: 4 }}
        ];
        function renderOrgRows() {{
            const box = document.getElementById('orgRows');
            box.innerHTML = '';
            orgItems.forEach((it, idx) => {{
                const r = document.createElement('div');
                r.style.cssText = 'display:grid; grid-template-columns:1.4fr 70px 90px; gap:8px; align-items:center;';
                r.innerHTML =
                    '<span style="font-size:13.5px; color:#cbd5e1;">' + it.name + '</span>' +
                    '<input type="number" min="0" max="50" value="' + it.count + '" oninput="orgItems[' + idx + '].count=Number(this.value);calcOrg()" style="padding:6px; border-radius:8px; background:var(--bg-page); border:1px solid var(--border); color:#fff; text-align:center;">' +
                    '<input type="number" min="0" step="100" value="' + it.cost + '" oninput="orgItems[' + idx + '].cost=Number(this.value);calcOrg()" style="padding:6px; border-radius:8px; background:var(--bg-page); border:1px solid var(--border); color:#34d399; text-align:center;">';
                box.appendChild(r);
            }});
        }}
        function calcOrg() {{
            const rate = (Number(document.getElementById('orgRate').value) || 0) / 100;
            const weeks = Math.max(1, Number(document.getElementById('orgWeeks').value) || 8);
            const totalDays = weeks * 7;
            let nominal = 0;
            const dayMap = new Map();
            orgItems.forEach(it => {{
                const cnt = Math.max(0, Math.floor(it.count || 0));
                const cost = Math.max(0, Math.round(it.cost || 0));
                nominal += cnt * cost;
                for (let i = 1; i <= cnt; i++) {{
                    const w = Math.min(weeks, Math.max(1, Math.round((i * weeks) / Math.max(1, cnt))));
                    const d = (w - 1) * 7 + it.wd;
                    dayMap.set(d, (dayMap.get(d) || 0) + cost);
                }}
            }});
            function sim(init) {{
                let b = init, minB = init, dem = 0;
                for (let d = 1; d <= totalDays; d++) {{
                    if (b > 0 && rate > 0) {{
                        const c = Math.min(b, Math.max(1, Math.round(b * rate)));
                        b -= c; dem += c;
                    }}
                    b -= (dayMap.get(d) || 0);
                    if (b < minB) minB = b;
                }}
                return {{ ok: minB >= 0, dem }};
            }}
            let lo = nominal, hi = Math.max(nominal + totalDays * 10, Math.ceil(nominal * Math.pow(1 + rate, totalDays + 2))), ans = hi;
            while (lo <= hi) {{
                const mid = Math.floor((lo + hi) / 2);
                if (sim(mid).ok) {{ ans = mid; hi = mid - 1; }} else {{ lo = mid + 1; }}
            }}
            const res = sim(ans);
            document.getElementById('orgReqOrfs').textContent = fmt(ans) + " Ӫ";
            document.getElementById('orgBreakdown').textContent =
                "Номинал встреч: " + fmt(nominal) + " Ӫ · Демерредж в копилку за " + weeks + " нед.: +" + fmt(res.dem) + " Ӫ";
        }}
        renderOrgRows();
        calcOrg();
    </script>
</body>
</html>"""


async def economy_landing_handler(request: web.Request) -> web.Response:
    """Обработчик маршрутов GET /igromarket и GET /economy — отдает публичный интерактивный лендинг игровой экономики."""
    bot = request.app.get("bot")
    bot_username = ""
    demurrage_rate = "1"
    welcome_bonus = "1500"

    if bot:
        try:
            me = await bot.get_me()
            if me and me.username:
                bot_username = me.username
        except Exception:
            pass

    if getattr(db, "pool", None) is not None and not db.pool.closed:
        try:
            demurrage_rate = str(await db.get_setting("demurrage_rate", "1"))
            welcome_bonus = str(await db.get_setting("welcome_bonus", "1500"))
        except Exception:
            pass

    html_content = render_economy_landing_html(
        bot_username=bot_username,
        demurrage_rate=demurrage_rate,
        welcome_bonus=welcome_bonus,
    )
    return web.Response(text=html_content, content_type="text/html", status=200)
