# XBalanseBot/app/services/economy_landing.py
"""
Публичный интерактивный веб-лендинг игровой экономики Орфов (Ӫ) и Игромаркета.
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
    """Рендерит самодостаточную HTML5-страницу лендинга игровой экономики с интерактивными симуляторами."""
    clean_bot = (bot_username or "").lstrip("@").strip()
    bot_url = f"https://t.me/{clean_bot}" if clean_bot else "#"
    bot_label = f"@{clean_bot}" if clean_bot else "Telegram-бот"

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Игровая экономика Орфов (Ӫ) и Игромаркет практик</title>
    <meta name="description" content="Интерактивный гид по экономике сообщества: нелинейный обмен практиками на Игромаркете, демерредж Сильвио Гезелля и закон сохранения баланса Σ = 0.">
    <style>
        :root {{
            --bg-main: #020617;
            --bg-card: #0f172a;
            --bg-inner: #090d16;
            --border: #1e293b;
            --border-accent: rgba(16, 185, 129, 0.35);
            --text-main: #f8fafc;
            --text-muted: #94a3b8;
            --text-dim: #64748b;
            --emerald: #10b981;
            --emerald-soft: rgba(16, 185, 129, 0.14);
            --cyan: #06b6d4;
            --cyan-soft: rgba(6, 182, 212, 0.14);
            --amber: #f59e0b;
            --amber-soft: rgba(245, 158, 11, 0.14);
            --rose: #f43f5e;
            --rose-soft: rgba(244, 63, 94, 0.14);
            --indigo: #6366f1;
            --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, Helvetica, Arial, sans-serif;
            --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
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
            background-color: var(--bg-main);
            color: var(--text-main);
            font-family: var(--font-sans);
            line-height: 1.6;
            -webkit-font-smoothing: antialiased;
        }}
        a {{
            color: inherit;
            text-decoration: none;
        }}
        .container {{
            max-width: 1160px;
            margin: 0 auto;
            padding: 0 20px;
        }}
        /* Header */
        .navbar {{
            position: sticky;
            top: 0;
            z-index: 50;
            background: rgba(2, 6, 23, 0.88);
            backdrop-filter: blur(12px);
            border-bottom: 1px solid var(--border);
        }}
        .navbar-inner {{
            height: 64px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 16px;
        }}
        .brand {{
            display: flex;
            align-items: center;
            gap: 10px;
            font-weight: 800;
            font-size: 17px;
            letter-spacing: -0.02em;
        }}
        .brand-mark {{
            width: 34px;
            height: 34px;
            border-radius: 10px;
            background: var(--emerald-soft);
            border: 1px solid var(--border-accent);
            color: #34d399;
            font-family: var(--font-mono);
            font-weight: 800;
            font-size: 16px;
            display: flex;
            align-items: center;
            justify-content: center;
        }}
        .nav-links {{
            display: flex;
            align-items: center;
            gap: 22px;
            font-size: 13px;
            color: var(--text-muted);
            overflow-x: auto;
        }}
        .nav-links a:hover {{
            color: var(--text-main);
        }}
        .btn-tg {{
            padding: 8px 14px;
            border-radius: 10px;
            background: var(--emerald);
            color: #022c22;
            font-weight: 700;
            font-size: 13px;
            white-space: nowrap;
            transition: opacity 0.15s ease;
        }}
        .btn-tg:hover {{
            opacity: 0.9;
        }}

        /* Sections */
        section {{
            margin-top: 32px;
        }}
        .card {{
            background: var(--bg-card);
            border: 1px solid var(--border);
            border-radius: 20px;
            padding: 28px;
        }}
        .card-accent {{
            border-color: var(--border-accent);
        }}
        .kicker {{
            font-size: 12px;
            font-weight: 600;
            color: #34d399;
            margin-bottom: 8px;
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 8px;
        }}
        .kicker-sep {{
            color: var(--text-dim);
        }}
        h1 {{
            font-size: clamp(24px, 3.5vw, 36px);
            font-weight: 800;
            letter-spacing: -0.025em;
            line-height: 1.2;
            margin-bottom: 14px;
        }}
        h2 {{
            font-size: clamp(19px, 2.4vw, 24px);
            font-weight: 800;
            letter-spacing: -0.02em;
            line-height: 1.3;
        }}
        h3 {{
            font-size: 16px;
            font-weight: 700;
            margin-bottom: 6px;
        }}
        .lead {{
            font-size: 15px;
            color: var(--text-muted);
            max-width: 780px;
        }}
        .grid-2 {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(310px, 1fr));
            gap: 20px;
            margin-top: 24px;
        }}
        .grid-3 {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
            gap: 16px;
            margin-top: 20px;
        }}
        .grid-4 {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
            gap: 14px;
            margin-top: 20px;
        }}
        .inner-box {{
            background: var(--bg-inner);
            border: 1px solid var(--border);
            border-radius: 14px;
            padding: 20px;
        }}
        .mono {{
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
        }}
        .bullet-list {{
            list-style: none;
            margin-top: 12px;
            display: flex;
            flex-direction: column;
            gap: 10px;
            font-size: 14px;
            color: #cbd5e1;
        }}
        .bullet-list li {{
            display: flex;
            align-items: flex-start;
            gap: 10px;
        }}
        .dot {{
            font-weight: 800;
            flex-shrink: 0;
        }}
        code {{
            font-family: var(--font-mono);
            font-size: 12px;
            padding: 2px 6px;
            border-radius: 6px;
            background: rgba(148, 163, 184, 0.12);
            color: #67e8f9;
        }}

        /* Interactive Buttons & Controls */
        .btn-row {{
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
            margin: 16px 0;
        }}
        .action-btn {{
            cursor: pointer;
            padding: 9px 14px;
            border-radius: 11px;
            border: 1px solid var(--border);
            background: var(--bg-inner);
            color: var(--text-main);
            font-size: 12.5px;
            font-weight: 600;
            font-family: var(--font-sans);
            transition: all 0.15s ease;
        }}
        .action-btn:hover {{
            background: #1e293b;
            border-color: #334155;
        }}
        .action-btn.primary {{
            background: var(--emerald-soft);
            border-color: var(--border-accent);
            color: #6ee7b7;
        }}
        .action-btn.primary:hover {{
            background: rgba(16, 185, 129, 0.24);
        }}
        .action-btn.active-tab {{
            background: #1e293b;
            border-color: #475569;
            color: #fff;
        }}

        /* Ledger Metric Value */
        .big-number {{
            font-family: var(--font-mono);
            font-variant-numeric: tabular-nums;
            font-size: 28px;
            font-weight: 800;
            margin: 8px 0;
        }}
        .formula-bar {{
            background: var(--bg-inner);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 14px 18px;
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
            margin-bottom: 16px;
        }}

        /* Step Highlight */
        .step-card {{
            transition: all 0.25s ease;
            position: relative;
        }}
        .step-card.active-step {{
            border-color: var(--emerald);
            box-shadow: 0 0 0 1px rgba(16, 185, 129, 0.3), 0 10px 25px -5px rgba(16, 185, 129, 0.15);
        }}

        /* Inputs & Sliders */
        input[type="range"] {{
            width: 100%;
            accent-color: var(--emerald);
            cursor: pointer;
        }}
        input[type="number"], input[type="text"], select {{
            background: var(--bg-main);
            border: 1px solid var(--border);
            color: var(--text-main);
            border-radius: 8px;
            padding: 7px 10px;
            font-size: 13px;
            font-family: var(--font-sans);
        }}
        input[type="number"]:focus, input[type="text"]:focus, select:focus {{
            outline: none;
            border-color: var(--emerald);
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            font-size: 12.5px;
        }}
        th, td {{
            padding: 10px 12px;
            text-align: left;
            border-bottom: 1px solid var(--border);
        }}
        th {{
            color: var(--text-muted);
            font-weight: 600;
            background: rgba(15, 23, 42, 0.7);
        }}
        .text-right {{
            text-align: right;
        }}
        footer {{
            margin-top: 56px;
            padding: 28px 0 40px;
            border-top: 1px solid var(--border);
            font-size: 12.5px;
            color: var(--text-dim);
            text-align: center;
        }}
        @media (max-width: 640px) {{
            .card {{
                padding: 20px 16px;
            }}
            .nav-links {{
                display: none;
            }}
        }}
    </style>
</head>
<body>
    <!-- Top Navigation -->
    <header class="navbar">
        <div class="container navbar-inner">
            <a href="#top" class="brand">
                <span class="brand-mark">Ӫ</span>
                <span>Игромаркет &amp; Экономика Орфов</span>
            </a>
            <nav class="nav-links">
                <a href="#pillars">Концепция</a>
                <a href="#igromarket">Нелинейный обмен</a>
                <a href="#zero-sum">Тренажёр Σ = 0</a>
                <a href="#calculator">Калькулятор курса</a>
                <a href="#demurrage">Симулятор демерреджа</a>
            </nav>
            <a href="{bot_url}" target="_blank" rel="noopener" class="btn-tg">Открыть {bot_label}</a>
        </div>
    </header>

    <main id="top" class="container">
        <!-- 1. HERO & CORE PILLARS -->
        <section id="pillars" class="card">
            <div class="kicker">
                <span>Внутренняя единица энергообмена Орф (Ӫ)</span>
                <span class="kicker-sep">·</span>
                <span>0% комиссия за переводы</span>
                <span class="kicker-sep">·</span>
                <span>Замкнутый контур Σ = 0</span>
            </div>
            <h1>Как устроена игровая экономика Орфов (Ӫ) и почему деньги в сообществе должны двигаться</h1>
            <p class="lead">
                Интерактивный гид по механике нелинейного обмена ценностями на Игромаркете, обеспечению орфов встречными обязательствами основателя (<code>ID-1 Игровая Казна</code>) и концепции «свободных денег» Сильвио Гезелля с ежедневным демерреджем в Общий Фонд (<code>@fund, ID-0</code>).
            </p>

            <div class="grid-2">
                <div class="inner-box">
                    <div style="display:flex; justify-content:space-between; font-size:12px; color:#34d399; font-family:var(--font-mono); margin-bottom:6px;">
                        <span>01. Фундамент единицы учёта</span>
                        <span style="color:var(--text-dim);">Ориентир: 1 Ӫ ≈ 1 ₽</span>
                    </div>
                    <h3>1. Орфы (Ӫ) — инструмент энергообмена</h3>
                    <ul class="bullet-list">
                        <li><span class="dot" style="color:var(--emerald);">•</span><span>Орфы используются для <b>нелинейного обмена практиками и ценностями</b> между участниками на Игромаркете (<code>/offer</code>), благодарностей под постами (<code>/donate</code>) и оплаты клубных событий.</span></li>
                        <li><span class="dot" style="color:var(--amber);">•</span><span><b>Правовой статус:</b> орфы — условная игровая единица учёта внутри сообщества (не является платёжным средством или ЦФА) и не подлежит обратному обмену на фиат.</span></li>
                        <li><span class="dot" style="color:var(--cyan);">•</span><span><b>Обеспечение обязательствами:</b> выпуск орфов создаёт минус на счёте <code>ID-1 (Игровая Казна)</code>, а оплата клубных эфиров и практик в момент выдачи ссылки гасит этот минус.</span></li>
                    </ul>
                </div>

                <div class="inner-box">
                    <div style="display:flex; justify-content:space-between; font-size:12px; color:#22d3ee; font-family:var(--font-mono); margin-bottom:6px;">
                        <span>02. Скорость обращения</span>
                        <span style="color:var(--text-dim);">0% за перевод · {demurrage_rate}% за простой</span>
                    </div>
                    <h3>2. Демерредж — плата за простой, а не за движение</h3>
                    <ul class="bullet-list">
                        <li><span class="dot" style="color:var(--cyan);">•</span><span>В обычной финансовой системе комиссией облагается <b>движение</b> денег, а хранение поощряется. У нас наоборот: <b>любые переводы орфов бесплатны (0%)</b>, а плата берётся только за <b>хранение без движения</b>.</span></li>
                        <li><span class="dot" style="color:var(--emerald);">•</span><span><b>Демерредж</b> — термин из морского дела (плата за простой судна в порту). Каждую ночь в <code>00:01 МСК</code> с положительного остатка удерживается <b>{demurrage_rate}%</b> (минимум 1 Ӫ) в <code>@fund (Общий Фонд ID-0)</code>.</span></li>
                        <li><span class="dot" style="color:var(--amber);">•</span><span>Накопленный в Фонде демерредж не сгорает — он автоматически возвращается активным участникам бонусами за отчёты и посты с <code>#хэштегами</code>!</span></li>
                    </ul>
                </div>
            </div>
        </section>

        <!-- 2. INTERACTIVE IGROMARKET NON-LINEAR EXCHANGE -->
        <section id="igromarket" class="card">
            <div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:14px; padding-bottom:18px; border-bottom:1px solid var(--border);">
                <div>
                    <div class="kicker">Почему прямой бартер «ты мне — я тебе» блокирует 90% обменов</div>
                    <h2>Нелинейный обмен практиками на Игромаркете в действии</h2>
                </div>
                <div style="display:flex; gap:8px;">
                    <button type="button" class="action-btn primary" onclick="nextExchangeStep()">▶ Следующий шаг цепочки</button>
                    <button type="button" class="action-btn" onclick="toggleBarterInfo()" id="barterToggleBtn">В чём проблема бартера?</button>
                </div>
            </div>

            <div id="barterInfoBox" class="inner-box" style="display:none; margin-top:16px; border-color:rgba(245,158,11,0.4);">
                <h3 style="color:#fcd34d;">Проблема двойного совпадения потребностей (Double Coincidence of Wants)</h3>
                <p style="font-size:13.5px; color:#cbd5e1; margin-top:6px;">
                    Если Анна проводит телесные практики и хочет попасть на разбор к Борису, а Борису сейчас не нужна телесная практика (ему нужна консультация по стратегии от Виктории), прямой бартер между Анной и Борисом невозможен. Введение расчётной единицы <b>Орф (Ӫ)</b> разрывает эту жёсткую парную сцепку: вы отдаёте ценность тому, кому она нужна сейчас, а получаете практику у любого другого участника или у самого клуба.
                </p>
            </div>

            <div class="grid-4" id="exchangeStepsGrid">
                <div class="inner-box step-card active-step" id="exStep0" onclick="setExchangeStep(0)" style="cursor:pointer;">
                    <div class="mono" style="font-size:11.5px; color:#34d399;">Шаг 1 · Эмиссия</div>
                    <h3 style="margin-top:4px;">Основатель → Анна</h3>
                    <p style="font-size:12.5px; color:var(--text-muted); margin-top:6px;">
                        Анна вступает в сообщество и получает стартовый пакет <b>+{welcome_bonus} Ӫ</b>. На счёте <code>ID-1 (Казна)</code> фиксируется обязательство основателя <b>-{welcome_bonus} Ӫ</b>.
                    </p>
                    <div class="mono" style="margin-top:12px; padding-top:10px; border-top:1px solid var(--border); font-size:12px; color:#34d399;">
                        Анна: +{welcome_bonus} Ӫ · Казна: -{welcome_bonus} Ӫ
                    </div>
                </div>

                <div class="inner-box step-card" id="exStep1" onclick="setExchangeStep(1)" style="cursor:pointer;">
                    <div class="mono" style="font-size:11.5px; color:#22d3ee;">Шаг 2 · Игромаркет А → Б</div>
                    <h3 style="margin-top:4px;">Анна → Борис (/offer)</h3>
                    <p style="font-size:12.5px; color:var(--text-muted); margin-top:6px;">
                        Анна покупает у Бориса разбор на Игромаркете за <b>500 Ӫ</b>. Борису не нужно ничего брать у Анны взамен — он получает ликвидные орфы.
                    </p>
                    <div class="mono" style="margin-top:12px; padding-top:10px; border-top:1px solid var(--border); font-size:12px; color:#22d3ee;">
                        ВВП практик: +500 Ӫ
                    </div>
                </div>

                <div class="inner-box step-card" id="exStep2" onclick="setExchangeStep(2)" style="cursor:pointer;">
                    <div class="mono" style="font-size:11.5px; color:#818cf8;">Шаг 3 · Перевод Б → В</div>
                    <h3 style="margin-top:4px;">Борис → Виктория (/send)</h3>
                    <p style="font-size:12.5px; color:var(--text-muted); margin-top:6px;">
                        Борис переводит полученные <b>500 Ӫ</b> Виктории за коуч-сессию (<code>/send @victoria 500</code>). Одни и те же 500 Ӫ создали уже 1000 Ӫ пользы!
                    </p>
                    <div class="mono" style="margin-top:12px; padding-top:10px; border-top:1px solid var(--border); font-size:12px; color:#818cf8;">
                        ВВП практик: +1000 Ӫ
                    </div>
                </div>

                <div class="inner-box step-card" id="exStep3" onclick="setExchangeStep(3)" style="cursor:pointer;">
                    <div class="mono" style="font-size:11.5px; color:#fbbf24;">Шаг 4 · Погашение долга</div>
                    <h3 style="margin-top:4px;">Виктория → Клуб (ID-1)</h3>
                    <p style="font-size:12.5px; color:var(--text-muted); margin-top:6px;">
                        Виктория оплачивает клубную практику основателя за <b>500 Ӫ</b>. Орфы возвращаются на счёт <code>ID-1 (Казна)</code> и <b>гасят минус основателя</b>!
                    </p>
                    <div class="mono" style="margin-top:12px; padding-top:10px; border-top:1px solid var(--border); font-size:12px; color:#fbbf24;">
                        Долг Казны погашен на 500 Ӫ
                    </div>
                </div>
            </div>
        </section>

        <!-- 3. INTERACTIVE ZERO-SUM SANDBOX (SIGMA = 0) -->
        <section id="zero-sum" class="card card-accent">
            <div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:14px; padding-bottom:18px; border-bottom:1px solid var(--border);">
                <div>
                    <div class="kicker">Интерактивный тренажёр бухгалтерии сообщества</div>
                    <h2>Трёхконтурная модель и закон сохранения баланса (Σ = 0)</h2>
                    <p style="font-size:13.5px; color:var(--text-muted); margin-top:4px;">
                        Нажимайте на кнопки операций и наблюдайте, как двигаются Орфы между Казной (ID-1), участниками и Общим Фондом (ID-0)
                    </p>
                </div>
                <div style="display:flex; align-items:center; gap:10px;">
                    <div class="inner-box mono" style="padding:8px 14px; font-size:13px;">
                        Сумма всех счетов: <strong style="color:#34d399;" id="sigmaBadge">Σ = 0 Ӫ</strong>
                    </div>
                    <button type="button" class="action-btn" onclick="applyLedger('reset')">↺ Сбросить</button>
                </div>
            </div>

            <div class="btn-row">
                <button type="button" class="action-btn" onclick="applyLedger('welcome')">+{welcome_bonus} Ӫ Вступление новичка</button>
                <button type="button" class="action-btn" onclick="applyLedger('p2p')" style="color:#67e8f9;">500 Ӫ Сделка на Игромаркете (А → Б)</button>
                <button type="button" class="action-btn" onclick="applyLedger('demurrage')" style="color:#fcd34d;">-{demurrage_rate}% Ночной демерредж (→ @fund)</button>
                <button type="button" class="action-btn" onclick="applyLedger('tag')" style="color:#6ee7b7;">+100 Ӫ Награда за #хэштег (Фонд → Автор)</button>
                <button type="button" class="action-btn primary" onclick="applyLedger('event')">600 Ӫ Оплата клубного события (Гасит минус Казны)</button>
            </div>

            <div class="formula-bar">
                <div>
                    <div style="font-size:11.5px; color:var(--text-muted);">Последняя операция:</div>
                    <div style="font-size:14px; font-weight:700;" id="lastActionTitle">Начальное состояние экосистемы (3 участника)</div>
                </div>
                <div class="mono" style="font-size:12.5px; color:#34d399; background:var(--bg-card); padding:6px 12px; border-radius:8px; border:1px solid var(--border);" id="lastActionFormula">
                    Казна (-4500 Ӫ) + Участники (+4100 Ӫ) + Фонд (+400 Ӫ) = 0 Ӫ
                </div>
            </div>

            <div class="grid-3">
                <div class="inner-box">
                    <div style="display:flex; justify-content:space-between; font-size:12px; color:#fda4af;">
                        <span>🏛 Игровая Казна (ID-1)</span>
                        <span class="mono">SUPER_ADMIN</span>
                    </div>
                    <div class="big-number" style="color:#fb7185;" id="valTreasury">-4 500 Ӫ</div>
                    <p style="font-size:12.5px; color:var(--text-muted);">
                        Отражает объём <b>встречных обязательств основателя</b> перед сообществом. При эмиссии уходит в минус; при оплате участниками клубных событий этот минус гасится.
                    </p>
                </div>

                <div class="inner-box">
                    <div style="display:flex; justify-content:space-between; font-size:12px; color:#67e8f9;">
                        <span>👥 Балансы Участников</span>
                        <span class="mono">Масса M</span>
                    </div>
                    <div class="big-number" style="color:#22d3ee;" id="valUsers">+4 100 Ӫ</div>
                    <p style="font-size:12.5px; color:var(--text-muted);">
                        Орфы на руках участников для покупок на Игромаркете (<code>/offer</code>), благодарностей (<code>/donate</code>, <code>/send</code>) и участия в событиях.
                    </p>
                    <div style="margin-top:12px; padding-top:8px; border-top:1px solid var(--border); display:flex; justify-content:space-between; font-size:12px;">
                        <span style="color:var(--text-dim);">Оборот практик (ВВП):</span>
                        <span class="mono" style="color:#67e8f9; font-weight:700;" id="valGdp">3 200 Ӫ (14 оп.)</span>
                    </div>
                </div>

                <div class="inner-box">
                    <div style="display:flex; justify-content:space-between; font-size:12px; color:#6ee7b7;">
                        <span>🏦 Общий Фонд (ID-0)</span>
                        <span class="mono">@fund</span>
                    </div>
                    <div class="big-number" style="color:#34d399;" id="valFund">+400 Ӫ</div>
                    <p style="font-size:12.5px; color:var(--text-muted);">
                        Общественный котёл племени, куда каждую ночь в <code>00:01 МСК</code> стекается {demurrage_rate}% демерреджа со всех неактивных балансов. Финансирует бонусы за посты с <code>#хэштегами</code>.
                    </p>
                </div>
            </div>
        </section>

        <!-- 4. INTERACTIVE COURSE & LABORATORY CALCULATOR -->
        <section id="calculator" class="card">
            <div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:14px; padding-bottom:18px; border-bottom:1px solid var(--border);">
                <div>
                    <div class="kicker">Интерактивный калькулятор курса / Лаборатории</div>
                    <h2>Сколько Орфов (Ӫ) нужно на курс с учётом демерреджа и как активность окупает участие</h2>
                    <p style="font-size:13.5px; color:var(--text-muted); margin-top:4px;">
                        Настройте количество эфиров, практик и дни недели: калькулятор рассчитает стартовый баланс для <b>100% пассивного участника</b> и покажет выгоду при обмене практиками
                    </p>
                </div>
                <button type="button" class="action-btn" onclick="resetCourseCalc()">↺ Пример: 8 недель (4 эфира, 8 практик, 2 интервизии)</button>
            </div>

            <div class="grid-2" style="align-items:start;">
                <!-- Left: Course Rows & Sliders -->
                <div class="inner-box">
                    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
                        <h3 style="margin:0;">1. События программы и дни списания</h3>
                        <button type="button" class="action-btn primary" style="padding:5px 10px; font-size:12px;" onclick="addCourseRow()">+ Добавить</button>
                    </div>
                    <div id="courseRowsContainer" style="display:flex; flex-direction:column; gap:8px;"></div>

                    <div style="margin-top:16px; padding-top:14px; border-top:1px solid var(--border); display:grid; grid-template-columns:1fr 1fr; gap:14px;">
                        <div>
                            <div style="display:flex; justify-content:space-between; font-size:12.5px; margin-bottom:6px;">
                                <span>Демерредж в день:</span>
                                <strong class="mono" style="color:#22d3ee;" id="lblCourseRate">1.0%</strong>
                            </div>
                            <input type="range" id="inpCourseRate" min="0" max="3" step="0.1" value="1.0" oninput="recalcCourse()">
                        </div>
                        <div>
                            <div style="display:flex; justify-content:space-between; font-size:12.5px; margin-bottom:6px;">
                                <span>Длительность:</span>
                                <strong class="mono" style="color:#fbbf24;" id="lblCourseWeeks">8 нед. (56 дн.)</strong>
                            </div>
                            <input type="range" id="inpCourseWeeks" min="1" max="16" step="1" value="8" oninput="recalcCourse()">
                        </div>
                    </div>

                    <!-- Active participant bonus slider -->
                    <div style="margin-top:16px; padding-top:14px; border-top:1px solid var(--border);">
                        <div style="display:flex; justify-content:space-between; font-size:12.5px; margin-bottom:6px;">
                            <span>💡 Активность участника (бонусы и практики в неделю):</span>
                            <strong class="mono" style="color:#34d399;" id="lblWeeklyEarned">0 Ӫ / нед. (Пассивный)</strong>
                        </div>
                        <input type="range" id="inpWeeklyEarned" min="0" max="1500" step="100" value="0" oninput="recalcCourse()">
                        <div style="font-size:11.5px; color:var(--text-dim); margin-top:4px;">
                            Передвиньте ползунок вправо, чтобы увидеть, сколько орфов останется у участника к концу курса, если он делится отчётами по <code>#хэштегам</code> или продаёт практики на Игромаркете.
                        </div>
                    </div>
                </div>

                <!-- Right: Results -->
                <div style="display:flex; flex-direction:column; gap:14px;">
                    <div class="inner-box" style="border-color:var(--border-accent); background:linear-gradient(145deg, rgba(6,78,59,0.28), #090d16);">
                        <div style="font-size:12px; color:#6ee7b7; font-weight:600;">Необходимый стартовый баланс (для 100% пассивного участника)</div>
                        <div style="display:flex; align-items:baseline; gap:12px; margin:8px 0;">
                            <div class="big-number" style="font-size:38px; color:#34d399; margin:0;" id="resRequiredOrfs">13 923 Ӫ</div>
                            <div class="mono" style="font-size:12px; color:var(--text-muted);">пакет: <strong style="color:#fff;" id="resRoundedOrfs">14 000 Ӫ</strong></div>
                        </div>
                        <p style="font-size:12.5px; color:#cbd5e1;" id="resSummaryText">
                            Даже если участник не совершит ни одного обмена, этого стартового баланса хватит на оплату всех событий курса с учётом ежедневного демерреджа.
                        </p>

                        <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px; margin-top:14px; padding-top:14px; border-top:1px solid var(--border);">
                            <div style="background:var(--bg-card); padding:10px 12px; border-radius:10px; border:1px solid var(--border);">
                                <div style="font-size:11px; color:var(--text-muted);">Номинал событий (в Казну ID-1)</div>
                                <div class="mono" style="font-size:17px; font-weight:800; color:#fff; margin-top:2px;" id="resNominalCost">10 000 Ӫ</div>
                            </div>
                            <div style="background:var(--bg-card); padding:10px 12px; border-radius:10px; border:1px solid var(--border);">
                                <div style="font-size:11px; color:var(--text-muted);">Демерредж за курс (в @fund)</div>
                                <div class="mono" style="font-size:17px; font-weight:800; color:#22d3ee; margin-top:2px;" id="resDemurrageCost">+3 923 Ӫ</div>
                            </div>
                        </div>
                    </div>

                    <div class="inner-box" style="display:flex; justify-content:space-between; align-items:center; gap:12px;">
                        <div>
                            <div style="font-size:12.5px; font-weight:700; color:#a5b4fc;">💳 С учётом разового «Кредита доверия» на финальном событии</div>
                            <div style="font-size:11.5px; color:var(--text-muted);">Если на последнем событии нажать кнопку «Взять кредит доверия» (овердрафт на 1 встречу)</div>
                        </div>
                        <div class="mono" style="font-size:18px; font-weight:800; color:#a5b4fc; white-space:nowrap;" id="resGraceOrfs">12 184 Ӫ</div>
                    </div>

                    <div class="inner-box" id="activeResultBox" style="display:flex; justify-content:space-between; align-items:center; gap:12px;">
                        <div>
                            <div style="font-size:12.5px; font-weight:700; color:#6ee7b7;">🚀 Остаток к концу курса с учётом вашей активности</div>
                            <div style="font-size:11.5px; color:var(--text-muted);" id="activeResultDesc">При заработке 0 Ӫ/нед. на практиках и хэштегах</div>
                        </div>
                        <div class="mono" style="font-size:18px; font-weight:800; color:#34d399; white-space:nowrap;" id="resActiveFinal">0 Ӫ</div>
                    </div>
                </div>
            </div>

            <!-- Weekly Table -->
            <div style="margin-top:20px; overflow-x:auto; border:1px solid var(--border); border-radius:12px;">
                <table>
                    <thead>
                        <tr>
                            <th>Неделя</th>
                            <th class="text-right">Баланс на начало</th>
                            <th class="text-right">Демерредж (→ @fund)</th>
                            <th class="text-right">Оплата событий</th>
                            <th>Расписание по дням недели</th>
                            <th class="text-right">Остаток на конец</th>
                        </tr>
                    </thead>
                    <tbody id="weeklyTableBody" class="mono"></tbody>
                </table>
            </div>
        </section>

        <!-- 5. DEMURRAGE DECAY CURVE & HISTORICAL CONTEXT -->
        <section id="demurrage" class="grid-2">
            <div class="card">
                <div class="kicker">Симулятор хранения орфов без движения</div>
                <h2>Кривая демерреджа по дням</h2>
                <p style="font-size:13px; color:var(--text-muted); margin-top:4px;">
                    Посмотрите, как тает баланс, если просто держать орфы на счёте без участия в событиях и обменах:
                </p>

                <div style="margin-top:16px; display:flex; flex-direction:column; gap:12px;">
                    <div>
                        <div style="display:flex; justify-content:space-between; font-size:12.5px; margin-bottom:4px;">
                            <span>Стартовый баланс без движения:</span>
                            <strong class="mono" style="color:#34d399;" id="lblSimInit">{welcome_bonus} Ӫ</strong>
                        </div>
                        <input type="range" id="inpSimInit" min="100" max="15000" step="100" value="{welcome_bonus}" oninput="runDecaySim()">
                    </div>
                    <div>
                        <div style="display:flex; justify-content:space-between; font-size:12.5px; margin-bottom:4px;">
                            <span>Период простоя (дней):</span>
                            <strong class="mono" style="color:#22d3ee;" id="lblSimDays">60 дней</strong>
                        </div>
                        <input type="range" id="inpSimDays" min="7" max="120" step="1" value="60" oninput="runDecaySim()">
                    </div>
                </div>

                <div style="display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-top:16px;">
                    <div class="inner-box" style="padding:14px;">
                        <div style="font-size:11.5px; color:var(--text-muted);">Останется на счёте</div>
                        <div class="mono" style="font-size:22px; font-weight:800; color:#fff; margin-top:4px;" id="simFinalBal">818 Ӫ</div>
                    </div>
                    <div class="inner-box" style="padding:14px;">
                        <div style="font-size:11.5px; color:var(--text-muted);">Перейдёт в Общий Фонд @fund</div>
                        <div class="mono" style="font-size:22px; font-weight:800; color:#34d399; margin-top:4px;" id="simFundCut">+682 Ӫ</div>
                    </div>
                </div>

                <div style="margin-top:16px; background:var(--bg-inner); border:1px solid var(--border); border-radius:12px; padding:14px;">
                    <svg id="decaySvg" viewBox="0 0 400 130" style="width:100%; height:130px; overflow:visible;"></svg>
                </div>
            </div>

            <div class="card">
                <div class="kicker">Философия и механики сообщества</div>
                <h2>Сильвио Гезелль, эксперимент в Вёргле и механики бота</h2>
                <div style="margin-top:14px; display:flex; flex-direction:column; gap:12px; font-size:13.5px; color:#cbd5e1;">
                    <div class="inner-box" style="padding:16px;">
                        <strong style="color:#fcd34d;">⚓ Почему «Демерредж»?</strong>
                        <p style="margin-top:4px; font-size:13px; color:var(--text-muted);">
                            В морском деле и яхтинге <i>démurrage</i> — это плата за простой судна в порту сверх нормы. Пока корабль плывёт и везёт груз — он создаёт ценность; когда стоит у причала как склад — он блокирует порт. В 1932 году в австрийском городе <b>Вёргль</b> ввели местные билеты с демерреджем 1%: скорость обращения выросла в 12–14 раз, жители построили мост, дороги и победили безработицу.
                        </p>
                    </div>
                    <div class="inner-box" style="padding:16px;">
                        <strong style="color:#6ee7b7;">💝 Благодарности под постами (<code>/donate</code> или <code>#донат</code>)</strong>
                        <p style="margin-top:4px; font-size:13px; color:var(--text-muted);">
                            Добавьте тег <code>#донат</code> или <code>/donate</code> в свой полезный пост в группе — бот автоматически прикрепит кнопку <b>«💝 Поблагодарить / Поддержать Ӫ»</b> с живым списком всех участников, поддержавших автора.
                        </p>
                    </div>
                    <div class="inner-box" style="padding:16px;">
                        <strong style="color:#67e8f9;">💳 Разовый кредит доверия и два тарифа событий</strong>
                        <p style="margin-top:4px; font-size:13px; color:var(--text-muted);">
                            У каждого события есть льготный тариф для подписчиков направления и разовый билет для гостей. А если перед началом эфира немного не хватило орфов, кнопка <b>«💳 Взять кредит доверия»</b> позволяет один раз уйти в минус и сразу получить ссылку на встречу.
                        </p>
                    </div>
                </div>
            </div>
        </section>
    </main>

    <footer>
        <div class="container">
            Игровая экономика Орфов (<span class="mono" style="color:#34d399;">Ӫ</span>) и Игромаркет практик · Замкнутый контур Σ = 0 · <a href="{bot_url}" style="color:#34d399;">{bot_label}</a>
        </div>
    </footer>

    <script>
        // 1. Non-linear exchange stepper
        let currentExStep = 0;
        function setExchangeStep(idx) {{
            currentExStep = idx;
            for (let i = 0; i < 4; i++) {{
                const el = document.getElementById('exStep' + i);
                if (el) {{
                    if (i === idx) el.classList.add('active-step');
                    else el.classList.remove('active-step');
                }}
            }}
        }}
        function nextExchangeStep() {{
            setExchangeStep((currentExStep + 1) % 4);
        }}
        function toggleBarterInfo() {{
            const box = document.getElementById('barterInfoBox');
            if (!box) return;
            box.style.display = box.style.display === 'none' ? 'block' : 'none';
        }}

        // 2. Zero-Sum Ledger Simulator (Sigma = 0)
        const WELCOME_BONUS = {int(float(welcome_bonus)) if str(welcome_bonus).replace('.','',1).isdigit() else 1500};
        const DEMURRAGE_RATE = {float(demurrage_rate) if str(demurrage_rate).replace('.','',1).isdigit() else 1.0};
        let ledger = {{
            treasury: -4500,
            users: 4100,
            fund: 400,
            gdp: 3200,
            tx: 14,
            title: 'Начальное состояние экосистемы (3 участника)',
            formula: 'Казна (-4500 Ӫ) + Участники (+4100 Ӫ) + Фонд (+400 Ӫ) = 0 Ӫ'
        }};

        function fmtNum(n) {{
            return Math.round(n).toLocaleString('ru-RU');
        }}

        function applyLedger(action) {{
            if (action === 'reset') {{
                ledger = {{
                    treasury: -4500,
                    users: 4100,
                    fund: 400,
                    gdp: 3200,
                    tx: 14,
                    title: 'Начальное состояние экосистемы (3 участника)',
                    formula: 'Казна (-4500 Ӫ) + Участники (+4100 Ӫ) + Фонд (+400 Ӫ) = 0 Ӫ'
                }};
            }} else if (action === 'welcome') {{
                const fromFund = Math.min(Math.max(0, ledger.fund), WELCOME_BONUS);
                const fromTreasury = WELCOME_BONUS - fromFund;
                ledger.fund -= fromFund;
                ledger.treasury -= fromTreasury;
                ledger.users += WELCOME_BONUS;
                ledger.tx += 1;
                ledger.title = 'Вступление участника (+' + fmtNum(WELCOME_BONUS) + ' Ӫ Welcome-бонус в режиме Stepwise)';
                ledger.formula = (fromFund > 0
                    ? 'Фонд (-' + fmtNum(fromFund) + ' Ӫ) и Казна (-' + fmtNum(fromTreasury) + ' Ӫ)'
                    : 'Казна ID-1 (-' + fmtNum(WELCOME_BONUS) + ' Ӫ)') + ' → Участник (+' + fmtNum(WELCOME_BONUS) + ' Ӫ) · Σ = 0';
            }} else if (action === 'p2p') {{
                ledger.gdp += 500;
                ledger.tx += 1;
                ledger.title = 'Обмен практиками на Игромаркете (500 Ӫ от Участника А к Участнику Б)';
                ledger.formula = 'Участник А (-500 Ӫ) → Участник Б (+500 Ӫ) · ВВП +500 Ӫ · Σ = 0';
            }} else if (action === 'demurrage') {{
                const cut = ledger.users > 0 ? Math.min(ledger.users, Math.max(1, Math.round(ledger.users * (DEMURRAGE_RATE / 100)))) : 0;
                ledger.users -= cut;
                ledger.fund += cut;
                ledger.tx += 1;
                ledger.title = 'Ночной демерредж ' + DEMURRAGE_RATE + '% (-' + fmtNum(cut) + ' Ӫ перетекли в Общий Фонд @fund)';
                ledger.formula = 'Участники (-' + fmtNum(cut) + ' Ӫ) → Общий Фонд ID-0 (+' + fmtNum(cut) + ' Ӫ) · Σ = 0';
            }} else if (action === 'tag') {{
                const reward = 100;
                const fromFund = Math.min(Math.max(0, ledger.fund), reward);
                const fromTreasury = reward - fromFund;
                ledger.fund -= fromFund;
                ledger.treasury -= fromTreasury;
                ledger.users += reward;
                ledger.tx += 1;
                ledger.title = 'Награда за полезный пост с #хэштегом (+100 Ӫ автору)';
                ledger.formula = 'Общий Фонд/Казна (-100 Ӫ) → Автор поста (+100 Ӫ) · Σ = 0';
            }} else if (action === 'event') {{
                const fee = Math.min(ledger.users, 600);
                if (fee > 0) {{
                    ledger.users -= fee;
                    ledger.treasury += fee;
                    ledger.gdp += fee;
                    ledger.tx += 1;
                    ledger.title = 'Оплата клубного события (' + fmtNum(fee) + ' Ӫ гасят минус Игровой Казны ID-1)';
                    ledger.formula = 'Участники (-' + fmtNum(fee) + ' Ӫ) → Казна ID-1 (+' + fmtNum(fee) + ' Ӫ, погашение долга) · Σ = 0';
                }}
            }}
            const sigma = ledger.treasury + ledger.users + ledger.fund;
            document.getElementById('sigmaBadge').textContent = 'Σ = ' + fmtNum(sigma) + ' Ӫ';
            document.getElementById('valTreasury').textContent = (ledger.treasury > 0 ? '+' : '') + fmtNum(ledger.treasury) + ' Ӫ';
            document.getElementById('valUsers').textContent = '+' + fmtNum(ledger.users) + ' Ӫ';
            document.getElementById('valFund').textContent = '+' + fmtNum(ledger.fund) + ' Ӫ';
            document.getElementById('valGdp').textContent = fmtNum(ledger.gdp) + ' Ӫ (' + ledger.tx + ' оп.)';
            document.getElementById('lastActionTitle').textContent = ledger.title;
            document.getElementById('lastActionFormula').textContent = ledger.formula;
        }}

        // 3. Interactive Course Calculator with Weekday Dropdowns
        const WEEKDAYS = [
            {{ value: 1, short: 'Пн', label: 'Пн — Понедельник' }},
            {{ value: 2, short: 'Вт', label: 'Вт — Вторник' }},
            {{ value: 3, short: 'Ср', label: 'Ср — Среда' }},
            {{ value: 4, short: 'Чт', label: 'Чт — Четверг' }},
            {{ value: 5, short: 'Пт', label: 'Пт — Пятница' }},
            {{ value: 6, short: 'Сб', label: 'Сб — Суббота' }},
            {{ value: 7, short: 'Вс', label: 'Вс — Воскресенье' }}
        ];

        let courseItems = [
            {{ id: 1, name: 'Эфиры', count: 4, cost: 1000, weekday: 6 }},
            {{ id: 2, name: 'Практики', count: 8, cost: 500, weekday: 1 }},
            {{ id: 3, name: 'Интервизии', count: 2, cost: 1000, weekday: 4 }}
        ];

        function renderCourseRows() {{
            const container = document.getElementById('courseRowsContainer');
            container.innerHTML = '';
            courseItems.forEach((item) => {{
                const row = document.createElement('div');
                row.style.cssText = 'display:grid; grid-template-columns: 1.4fr 1.2fr 65px 85px auto; gap:6px; align-items:center; background:var(--bg-card); padding:8px; border-radius:10px; border:1px solid var(--border);';
                const opts = WEEKDAYS.map(w => '<option value="' + w.value + '"' + (w.value === item.weekday ? ' selected' : '') + '>' + w.label + '</option>').join('');
                row.innerHTML =
                    '<input type="text" value="' + item.name + '" onchange="updateCourseItem(' + item.id + ', \\'name\\', this.value)" style="width:100%;">' +
                    '<select onchange="updateCourseItem(' + item.id + ', \\'weekday\\', Number(this.value))" style="width:100%; color:#67e8f9;">' + opts + '</select>' +
                    '<input type="number" min="0" max="100" value="' + item.count + '" oninput="updateCourseItem(' + item.id + ', \\'count\\', Number(this.value))" style="width:100%; text-align:center;" title="Количество">' +
                    '<input type="number" min="0" step="100" value="' + item.cost + '" oninput="updateCourseItem(' + item.id + ', \\'cost\\', Number(this.value))" style="width:100%; text-align:center; color:#6ee7b7;" title="Цена в Орфах">' +
                    '<button type="button" onclick="removeCourseRow(' + item.id + ')" style="background:none; border:none; color:#64748b; cursor:pointer; padding:4px; font-size:14px;" title="Удалить">✕</button>';
                container.appendChild(row);
            }});
        }}

        function updateCourseItem(id, field, val) {{
            courseItems = courseItems.map(it => it.id === id ? Object.assign({{}}, it, {{ [field]: val }}) : it);
            recalcCourse();
        }}
        function addCourseRow() {{
            courseItems.push({{ id: Date.now(), name: 'Разбор / Практика', count: 2, cost: 500, weekday: 3 }});
            renderCourseRows();
            recalcCourse();
        }}
        function removeCourseRow(id) {{
            if (courseItems.length <= 1) return;
            courseItems = courseItems.filter(it => it.id !== id);
            renderCourseRows();
            recalcCourse();
        }}
        function resetCourseCalc() {{
            courseItems = [
                {{ id: 1, name: 'Эфиры', count: 4, cost: 1000, weekday: 6 }},
                {{ id: 2, name: 'Практики', count: 8, cost: 500, weekday: 1 }},
                {{ id: 3, name: 'Интервизии', count: 2, cost: 1000, weekday: 4 }}
            ];
            document.getElementById('inpCourseRate').value = '1.0';
            document.getElementById('inpCourseWeeks').value = '8';
            document.getElementById('inpWeeklyEarned').value = '0';
            renderCourseRows();
            recalcCourse();
        }}

        function getEventDay(idx1, count, weeks, weekday) {{
            const targetWeek = Math.min(weeks, Math.max(1, Math.round((idx1 * weeks) / Math.max(1, count))));
            return Math.min(weeks * 7, Math.max(1, (targetWeek - 1) * 7 + weekday));
        }}

        function simulateCourse(initBal, dayMap, ratePct, totalDays, weeklyEarned) {{
            let bal = Math.round(initBal);
            let minBal = bal;
            let totalDem = 0;
            const rate = ratePct / 100;
            const days = [];
            for (let d = 1; d <= totalDays; d++) {{
                const startBal = bal;
                let cut = 0;
                if (bal > 0 && rate > 0) {{
                    cut = Math.min(bal, Math.max(1, Math.round(bal * rate)));
                    bal -= cut;
                    totalDem += cut;
                }}
                if (weeklyEarned > 0 && d % 7 === 4) {{
                    bal += weeklyEarned;
                }}
                const ev = dayMap.get(d);
                const evCost = ev ? ev.cost : 0;
                const evLabels = ev ? ev.labels : [];
                bal -= evCost;
                if (bal < minBal) minBal = bal;
                days.push({{
                    day: d,
                    week: Math.ceil(d / 7),
                    weekday: ((d - 1) % 7) + 1,
                    startBal,
                    cut,
                    evCost,
                    evLabels,
                    endBal: bal
                }});
            }}
            return {{ ok: minBal >= 0, minBal, totalDem, finalBal: bal, days }};
        }}

        function recalcCourse() {{
            const ratePct = Number(document.getElementById('inpCourseRate').value) || 0;
            const weeks = Number(document.getElementById('inpCourseWeeks').value) || 8;
            const weeklyEarned = Number(document.getElementById('inpWeeklyEarned').value) || 0;
            const totalDays = weeks * 7;

            document.getElementById('lblCourseRate').textContent = ratePct.toFixed(1) + '%';
            document.getElementById('lblCourseWeeks').textContent = weeks + ' нед. (' + totalDays + ' дн.)';
            document.getElementById('lblWeeklyEarned').textContent = weeklyEarned > 0 ? ('+' + fmtNum(weeklyEarned) + ' Ӫ / нед.') : '0 Ӫ / нед. (Пассивный)';

            let nominal = 0;
            let totalEvents = 0;
            const dayMap = new Map();
            let lastEvDay = 0;
            let lastSingleCost = 0;

            courseItems.forEach(it => {{
                const cnt = Math.max(0, Math.floor(it.count || 0));
                const cost = Math.max(0, Math.round(it.cost || 0));
                const wd = Math.min(7, Math.max(1, it.weekday || 1));
                nominal += cnt * cost;
                totalEvents += cnt;
                for (let i = 1; i <= cnt; i++) {{
                    const d = getEventDay(i, cnt, weeks, wd);
                    const cur = dayMap.get(d) || {{ cost: 0, labels: [] }};
                    cur.cost += cost;
                    cur.labels.push(it.name + ' #' + i + ' (' + fmtNum(cost) + ' Ӫ)');
                    dayMap.set(d, cur);
                    if (d > lastEvDay || (d === lastEvDay && cost > lastSingleCost)) {{
                        lastEvDay = d;
                        lastSingleCost = cost;
                    }}
                }}
            }});

            // Binary search for 100% passive participant (weeklyEarned = 0)
            let low = nominal;
            let high = Math.max(nominal + totalDays * 10, Math.ceil(nominal * Math.pow(1 + ratePct / 100, totalDays + 2)));
            let reqOrfs = high;
            while (low <= high) {{
                const mid = Math.floor((low + high) / 2);
                const sim = simulateCourse(mid, dayMap, ratePct, totalDays, 0);
                if (sim.ok) {{
                    reqOrfs = mid;
                    high = mid - 1;
                }} else {{
                    low = mid + 1;
                }}
            }}

            const passiveSim = simulateCourse(reqOrfs, dayMap, ratePct, totalDays, 0);

            // With 1-time Grace Credit on last single event
            let graceOrfs = reqOrfs;
            if (lastEvDay > 0 && lastSingleCost > 0) {{
                let gLow = Math.max(0, nominal - lastSingleCost);
                let gHigh = reqOrfs;
                while (gLow <= gHigh) {{
                    const mid = Math.floor((gLow + gHigh) / 2);
                    const sim = simulateCourse(mid, dayMap, ratePct, totalDays, 0);
                    const valid = sim.days.every(r => r.day < lastEvDay ? r.endBal >= 0 : r.endBal >= -lastSingleCost);
                    if (valid) {{
                        graceOrfs = mid;
                        gHigh = mid - 1;
                    }} else {{
                        gLow = mid + 1;
                    }}
                }}
            }}

            // Active simulation starting from reqOrfs
            const activeSim = simulateCourse(reqOrfs, dayMap, ratePct, totalDays, weeklyEarned);

            const roundedPkg = Math.ceil(reqOrfs / 500) * 500;
            const demPct = nominal > 0 ? ((passiveSim.totalDem / nominal) * 100).toFixed(1) : '0.0';

            document.getElementById('resRequiredOrfs').textContent = fmtNum(reqOrfs) + ' Ӫ';
            document.getElementById('resRoundedOrfs').textContent = fmtNum(roundedPkg) + ' Ӫ';
            document.getElementById('resNominalCost').textContent = fmtNum(nominal) + ' Ӫ';
            document.getElementById('resDemurrageCost').textContent = '+' + fmtNum(passiveSim.totalDem) + ' Ӫ (+' + demPct + '%)';
            document.getElementById('resGraceOrfs').textContent = fmtNum(graceOrfs) + ' Ӫ';
            document.getElementById('resActiveFinal').textContent = fmtNum(activeSim.finalBal) + ' Ӫ';
            document.getElementById('activeResultDesc').textContent = weeklyEarned > 0
                ? ('При активности +' + fmtNum(weeklyEarned) + ' Ӫ/нед. (всего +' + fmtNum(weeklyEarned * weeks) + ' Ӫ за курс)')
                : 'При 0 Ӫ/нед. (100% пассивный режим — выход ровно в 0 Ӫ)';

            // Render weekly table
            const tbody = document.getElementById('weeklyTableBody');
            tbody.innerHTML = '';
            const wdShort = ['', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
            for (let w = 1; w <= weeks; w++) {{
                const wDays = activeSim.days.filter(d => d.week === w);
                if (!wDays.length) continue;
                const sBal = wDays[0].startBal;
                const eBal = wDays[wDays.length - 1].endBal;
                const wDem = wDays.reduce((a, b) => a + b.cut, 0);
                const wCost = wDays.reduce((a, b) => a + b.evCost, 0);
                const tags = [];
                wDays.forEach(d => {{
                    d.evLabels.forEach(l => tags.push('<span style="display:inline-block; background:#090d16; border:1px solid #1e293b; padding:2px 7px; border-radius:6px; margin:2px; font-family:var(--font-sans); font-size:11px;">' + wdShort[d.weekday] + ' (Д' + d.day + '): ' + l + '</span>'));
                }});
                const tr = document.createElement('tr');
                tr.innerHTML =
                    '<td style="font-weight:700; color:#fff;">Неделя ' + w + ' <span style="color:#64748b; font-weight:400;">(Д' + ((w-1)*7+1) + '–Д' + (w*7) + ')</span></td>' +
                    '<td class="text-right">' + fmtNum(sBal) + ' Ӫ</td>' +
                    '<td class="text-right" style="color:#22d3ee;">-' + fmtNum(wDem) + ' Ӫ</td>' +
                    '<td class="text-right" style="color:#fcd34d;">-' + fmtNum(wCost) + ' Ӫ</td>' +
                    '<td>' + (tags.length ? tags.join('') : '<span style="color:#475569; font-family:var(--font-sans);">Без платных событий</span>') + '</td>' +
                    '<td class="text-right" style="font-weight:700; color:#34d399;">' + fmtNum(eBal) + ' Ӫ</td>';
                tbody.appendChild(tr);
            }}
        }}

        // 4. Pure Demurrage Decay Simulator
        function runDecaySim() {{
            const init = Number(document.getElementById('inpSimInit').value) || 1500;
            const days = Number(document.getElementById('inpSimDays').value) || 60;
            document.getElementById('lblSimInit').textContent = fmtNum(init) + ' Ӫ';
            document.getElementById('lblSimDays').textContent = days + ' дн.';

            const rate = DEMURRAGE_RATE / 100;
            let bal = init;
            const hist = [bal];
            for (let d = 1; d <= days; d++) {{
                if (bal > 0 && rate > 0) {{
                    const cut = Math.min(bal, Math.max(1, Math.round(bal * rate)));
                    bal = Math.max(0, bal - cut);
                }}
                hist.push(bal);
            }}
            const burned = init - bal;
            document.getElementById('simFinalBal').textContent = fmtNum(bal) + ' Ӫ';
            document.getElementById('simFundCut').textContent = '+' + fmtNum(burned) + ' Ӫ';

            // Draw SVG curve
            const svg = document.getElementById('decaySvg');
            const W = 400, H = 120;
            const pts = hist.map((v, idx) => {{
                const x = (idx / Math.max(1, days)) * W;
                const y = H - (v / Math.max(1, init)) * (H - 14) - 7;
                return x.toFixed(1) + ',' + y.toFixed(1);
            }}).join(' ');
            const areaPts = '0,' + H + ' ' + pts + ' ' + W + ',' + H;
            svg.innerHTML =
                '<defs><linearGradient id="gDecay" x1="0" y1="0" x2="0" y2="1">' +
                '<stop offset="0%" stop-color="#10b981" stop-opacity="0.35"/>' +
                '<stop offset="100%" stop-color="#10b981" stop-opacity="0.0"/>' +
                '</linearGradient></defs>' +
                '<polygon points="' + areaPts + '" fill="url(#gDecay)"/>' +
                '<polyline fill="none" stroke="#10b981" stroke-width="2.5" points="' + pts + '"/>';
        }}

        // Init on load
        renderCourseRows();
        recalcCourse();
        runDecaySim();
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
