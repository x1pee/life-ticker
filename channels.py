import time

import trading
from api import TelegramError
from card import render
from domain import D, Issue, fmt, pct, replace_line, units


def inspect(api, bot_id, u, channel, role):
    chat = api("getChat", chat_id=channel)
    group = chat.get("type") in ("group", "supergroup") and role == "channel"
    if chat.get("type") != "channel" and not group:
        raise Issue("Выбери свой канал или группу. Для закрепа нужен канал.")
    cid = chat["id"]
    owner = api("getChatMember", chat_id=cid, user_id=u)
    if owner.get("status") != "creator":
        raise Issue("Подключить можно только свой канал.")
    bot = api("getChatMember", chat_id=cid, user_id=bot_id)
    if group:
        if bot.get("status") != "administrator":
            raise Issue(
                "Добавь бота администратором своей группы и повтори подключение."
            )
        return chat
    right = "can_post_messages" if role == "channel" else "can_edit_messages"
    if bot.get("status") != "administrator" or not bot.get(right):
        raise Issue(
            "Добавь бота администратором с правом "
            + ("публикации." if role == "channel" else "редактирования сообщений.")
        )
    return chat


def change_line(ticker, a, b):
    symbol, sign = ("📈", "+") if b > a else ("📉", "−")
    return (
        f"{symbol} $" + ticker + f" · {fmt(b)} · {sign}{fmt(abs(b - a))} ({pct(a, b)})"
    )


def pin_content(chat, *, buttons=None):
    pin = chat.get("pinned_message", {})
    if (
        not (pin.get("text") or (pin.get("photo") and pin.get("caption")))
        or pin.get("media_group_id")
        or (pin.get("reply_markup") and pin["reply_markup"] != buttons)
        or pin.get("via_bot")
        or pin.get("rich_message")
    ):
        raise Issue(
            "Нужен текстовый закреп или фото с подписью, без кнопок и альбома. Добавь отдельную строку {coin}."
        )
    return {
        **pin,
        "text": pin.get("text") or pin["caption"],
        "entities": pin.get("entities") or pin.get("caption_entities", []),
    }


def binding(chat, role):
    record = {"id": chat["id"], "title": chat["title"]}
    if role == "pin":
        msg = pin_content(chat)
        sample, _ = replace_line(
            msg["text"],
            msg.get("entities", []),
            "{coin}",
            "📈 $VMT · 105,23 · +5,23 (+5,23%)",
            "https://t.me/",
        )
        if units(sample) > 1024:
            raise Issue("Подпись к фото длиннее 1024 символов. Сократи закреп.")
        record.update(pin=msg["message_id"], marker="{coin}")
    return record


def link_for(chat, message_id):
    if chat.get("username"):
        return "https://t.me/" + chat["username"] + "/" + str(message_id)
    cid = str(chat["id"])
    if chat.get("type") == "group":
        return f"group/{abs(int(cid))}/{message_id}"
    if not cid.startswith("-100"):
        raise Issue("Не удалось получить ссылку на пост.")
    return "https://t.me/c/" + cid[4:] + "/" + str(message_id)


def fixed_card(api, db, chat, pin, photo, line, url):
    """Keep the live caption below a directly bound price line, including on undo."""
    owner = getattr(api, "admin", None)
    ranked = pin["uid"] == owner and db.profile(owner)["ticker"] == "VMT"
    readable = (chat.get("pinned_message") or {}).get("message_id") == pin["pin"]
    if readable:
        # If Telegram stops exposing this post, never fall back to replacing
        # the full caption after we have seen an editable personal message.
        if not pin["read_pin"]:
            with db.conn:
                db.q(
                    "UPDATE links SET read_pin=1 WHERE uid=? AND role='pin' AND chat=? AND pin=?",
                    (pin["uid"], pin["chat"], pin["pin"]),
                )
        previous = chat["pinned_message"].get("reply_markup")
        msg = pin_content(
            chat,
            buttons=previous
            if ranked and previous in (trading.legacy_buttons(), trading.pin_buttons())
            else None,
        )
        first = msg["text"].partition("\n")[0]
        if first not in (pin["marker"], line):
            raise Issue(
                "Первая строка изменилась. Восстанови строку с курсом и нажми /retry."
            )
        # Telegram may shorten the original entity after a manual caption edit.
        # Only the managed first line is ours. Preserve all formatting below it.
        remaining = [
            item
            for item in msg["entities"]
            if not (
                item["offset"] + item["length"] <= units(first)
                and item["type"] in ("text_link", "cashtag", "url", "phone_number")
            )
        ]
        text, entities = replace_line(msg["text"], remaining, first, line, url)
    elif pin["read_pin"]:
        raise Issue("Прежний закреп недоступен. Верни его в закреп и нажми /retry.")
    else:
        text, entities = replace_line("{coin}", [], "{coin}", line, url)
    # A manually crossed-out heading pauses the standings until its owner
    # removes the strike. Preserve the entire live suffix, including formatting.
    heading = "🏆 Топ-5 · VMT"
    title = text.find("\n" + heading)
    if ranked and title >= 0:
        start = units(text[: title + 1])
        if any(
            e["type"] == "strikethrough"
            and e["offset"] <= start
            and e["offset"] + e["length"] >= start + units(heading)
            for e in entities
        ):
            ranked = False
    if ranked:
        board = trading.ranking_text(db, owner)
        old = (
            db.one(
                "SELECT * FROM pin_ranking WHERE chat=? AND msg=?",
                pin["chat"],
                pin["pin"],
            )
            or {}
        )
        for known in (old.get("current"), old.get("pending")):
            if known and "\n\n" + known in text:
                section = "\n\n" + known
                start = text.index(section)
                left = units(text[:start])
                right = left + units(section)
                if any(
                    ent["offset"] < right and ent["offset"] + ent["length"] > left
                    for ent in entities
                ):
                    raise Issue("Убери форматирование у топа в закрепе, затем /retry.")
                for ent in entities:
                    if ent["offset"] >= right:
                        ent["offset"] -= right - left
                text = text[:start] + text[start + len(section) :]
                break
        if "\n🏆 Топ-5 · VMT" in text:
            raise Issue("Топ изменён вручную. Удали только его блок, затем /retry.")
        text += "\n\n" + board
        if (
            readable
            and msg["text"] == text
            and msg["entities"] == entities
            and not previous
            and msg.get("photo")
            and msg["photo"][-1].get("file_id") == photo
        ):
            with db.conn:
                db.q("DELETE FROM meta WHERE key='refresh_top'")
            return
    if units(text) > 1024:
        raise Issue("Сократи подпись к фото до 1024 символов и нажми /retry.")
    media = {"type": "photo", "caption": text, "caption_entities": entities}
    if readable and msg.get("show_caption_above_media"):
        media["show_caption_above_media"] = True
    extra = {}
    if readable and previous:
        extra["reply_markup"] = {"inline_keyboard": []}
    if ranked:
        with db.conn:
            db.q(
                "INSERT INTO pin_ranking(chat,msg,pending) VALUES(?,?,?) ON CONFLICT(chat,msg) DO UPDATE SET pending=excluded.pending",
                (pin["chat"], pin["pin"], board),
            )
    if isinstance(photo, bytes):
        extra["_files"] = {"card": ("card.png", "image/png", photo)}
        media["media"] = "attach://card"
    else:
        media["media"] = photo
    try:
        api(
            "editMessageMedia",
            chat_id=pin["chat"],
            message_id=pin["pin"],
            media=media,
            **extra,
        )
    except TelegramError as exc:
        if not exc.unchanged:
            raise

    if pin["uid"] == owner and not ranked:
        with db.conn:
            db.q("DELETE FROM meta WHERE key='refresh_top'")
    if ranked:
        with db.conn:
            db.q(
                "UPDATE pin_ranking SET current=?,pending=NULL WHERE chat=? AND msg=?",
                (board, pin["chat"], pin["pin"]),
            )
            db.q("DELETE FROM meta WHERE key='refresh_top'")


def repair_price_link(api, bot_id, db, edited):
    """Only extend the existing, shortened link on the owner's bound VMT photo."""
    pin = db.link(api.admin, "pin")
    if (
        not pin
        or not pin["direct"]
        or edited.get("chat", {}).get("id") != pin["chat"]
        or edited.get("message_id") != pin["pin"]
    ):
        return
    e = trading.current(db, api.admin)
    if (
        not e
        or e["state"] != "done"
        or e["url"] != pin["last_url"]
        or e["pin_id"] != pin["pin"]
        or e["pin_chat"] != pin["chat"]
    ):
        return
    size = units(pin["marker"])

    def short_link(msg):
        if (
            not msg.get("photo")
            or msg.get("reply_markup")
            or msg.get("media_group_id")
            or msg.get("caption", "").partition("\n")[0] != pin["marker"]
        ):
            return None
        top = [t for t in msg.get("caption_entities", []) if t["offset"] < size]
        if (
            len(top) == 1
            and top[0].get("type") == "text_link"
            and top[0].get("url") == e["url"]
            and top[0]["offset"] == 0
            and 0 < top[0]["length"] < size
        ):
            return top[0]
        return None

    if not short_link(edited):
        return
    live = inspect(api, bot_id, api.admin, pin["chat"], "pin").get("pinned_message", {})
    if (
        live.get("message_id") != pin["pin"]
        or live.get("caption") != edited.get("caption")
        or live.get("caption_entities") != edited.get("caption_entities")
    ):
        return
    link = short_link(live)
    if not link:
        return
    entities = [
        dict(t, length=size) if t == link else t for t in live["caption_entities"]
    ]
    api(
        "editMessageCaption",
        chat_id=pin["chat"],
        message_id=pin["pin"],
        caption=live["caption"],
        caption_entities=entities,
        show_caption_above_media=live.get("show_caption_above_media", False),
    )


def refresh_ranking(api, bot_id, db):
    if not db.one("SELECT 1 FROM meta WHERE key='refresh_top'"):
        return
    owner = api.admin
    pin = db.link(owner, "pin")
    e = trading.current(db, owner)
    if (
        not pin
        or not e
        or not pin["direct"]
        or e["state"] != "done"
        or pin["last_url"] != e["url"]
    ):
        return
    previous = db.one(
        "SELECT current FROM pin_ranking WHERE chat=? AND msg=?",
        pin["chat"],
        pin["pin"],
    )
    if previous and previous["current"] == trading.ranking_text(db, owner):
        with db.conn:
            db.q("DELETE FROM meta WHERE key='refresh_top'")
        return
    update_pin(api, bot_id, db, e)


def update_pin(api, bot_id, db, event):
    u = event["uid"]
    pin = db.link(u, "pin")
    if not pin or (pin["chat"], pin["pin"]) != (event["pin_chat"], event["pin_id"]):
        raise Issue("Привязка закрепа изменилась. Другие сообщения не затронуты.")
    if db.latest(u)["id"] != event["id"]:
        raise Issue("Уже есть более свежая запись.")
    chat = inspect(api, bot_id, u, pin["chat"], "pin")
    if pin["direct"]:
        text = change_line(event["ticker"], D(event["before"]), D(event["after"]))
        fixed_card(api, db, chat, pin, event["photo"], text, event["url"])
        with db.conn:
            db.q(
                "UPDATE links SET marker=?,last_url=? WHERE uid=? AND role='pin'",
                (text, event["url"], u),
            )
            db.q("UPDATE moves SET state='done' WHERE nonce=?", (event["nonce"],))
        return
    msg = pin_content(chat)
    if msg["message_id"] != pin["pin"]:
        raise Issue("В канале другой закреп. Подключи его заново через /pin.")
    new = change_line(event["ticker"], D(event["before"]), D(event["after"]))
    old = pin["marker"]
    entities = msg.get("entities", [])

    def has_link(txt, url):
        lines = msg["text"].split("\n")
        if lines.count(txt) != 1:
            return False
        prefix = "\n".join(lines[: lines.index(txt)])
        pos = units(prefix) + int(lines.index(txt) > 0)
        return any(
            e["type"] == "text_link"
            and e["offset"] == pos
            and e["length"] == units(txt)
            and e.get("url") == url
            for e in entities
        )

    # A previous network timeout can occur after Telegram already accepted the edit.
    if not has_link(new, event["url"]):
        if pin["last_url"] and not has_link(old, pin["last_url"]):
            raise Issue(
                "Строка закрепа изменена вручную. Проверь её и подключи /pin заново."
            )
        text, edited = replace_line(msg["text"], entities, old, new, event["url"])
        if units(text) > 1024:
            raise Issue(
                "Сократи закреп, чтобы подпись к фото поместилась в 1024 символа."
            )
        try:
            api(
                "editMessageMedia",
                chat_id=pin["chat"],
                message_id=pin["pin"],
                media={
                    "type": "photo",
                    "media": event["photo"],
                    "caption": text,
                    "caption_entities": edited,
                    "show_caption_above_media": msg.get(
                        "show_caption_above_media", False
                    ),
                },
            )
        except TelegramError as exc:
            if not exc.unchanged:
                raise
    with db.conn:
        db.q(
            "UPDATE links SET marker=?,last_url=? WHERE uid=? AND role='pin'",
            (new, event["url"], u),
        )
        db.q("UPDATE moves SET state='done' WHERE id=?", (event["id"],))


def send_pair(api, chat_id, first, second, caption, *, private=False, entities=None):
    """Reuse the preview when available. Telegram groups both photos in one request."""
    files = {}
    media = []
    for name, picture in (("candles", first), ("line", second)):
        if isinstance(picture, bytes):
            files[name] = (name + ".png", "image/png", picture)
            picture = "attach://" + name
        media.append({"type": "photo", "media": picture})
    media[0]["caption"] = caption
    if entities:
        media[0]["caption_entities"] = entities
    result = api(
        "sendMediaGroup",
        chat_id=chat_id,
        media=media,
        _files=files,
        protect_content=private,
    )
    if (
        not isinstance(result, list)
        or len(result) != 2
        or not all(
            isinstance(item, dict)
            and item.get("message_id", 0) > 0
            and item.get("photo")
            and item["photo"][-1].get("file_id")
            and item.get("chat", {}).get("id") == chat_id
            for item in result
        )
    ):
        raise TelegramError(0)
    a, b = result
    if (
        a["message_id"] == b["message_id"]
        or not a.get("media_group_id")
        or a["media_group_id"] != b.get("media_group_id")
    ):
        raise TelegramError(0)
    return a, b


def caption_fields(event, owner):
    text = change_line(event["ticker"], D(event["before"]), D(event["after"]))
    if event["public"] and event["reason"]:
        text += "\n\n" + event["reason"]
    if trading.enabled(event, owner) and event["style"] != "album":
        return {"caption": text, "reply_markup": trading.pin_buttons(event)}
    if event.get("currency", "PXP") != "PXP":
        text = text.replace(
            " · " + fmt(event["after"]) + " · ",
            " · " + fmt(event["after"]) + " " + event["currency"] + " · ",
            1,
        )
    text, entities = trading.linked_caption(event, owner, text)
    return {"caption": text, **({"caption_entities": entities} if entities else {})}


def post_caption(event, owner=None):
    return caption_fields(event, owner)["caption"]


def deliver(api, bot_id, db, u):
    e = db.latest(u)
    if not e or e["state"] == "private":
        return "Сохранено в личном графике."
    if e["state"] == "done":
        return (
            "Опубликовано в группе."
            if e["url"].startswith("group/")
            else "Опубликовано · " + e["url"]
        )
    channel = db.link(u, "channel")
    if not channel or channel["chat"] != e["channel"]:
        raise Issue("Канал отсоединён. Запись сохранена только в истории.")
    if e["state"] in ("unknown", "sending"):
        if e["style"] == "album":
            return "Проверь канал. Если альбом вышел, перешли обе фотографии вместе из канала. Иначе открой /resolve."
        return "Telegram не подтвердил отправку. Проверь канал. Если пост есть, перешли его сюда. Если нет, выбери /resolve."
    if not e["url"]:
        try:
            chat = inspect(api, bot_id, u, e["channel"], "channel")
        except (Issue, TelegramError):
            db.mark(e, "failed")
            return "Цена сохранена. Проверь права публикации, затем /retry."
        fields = caption_fields(e, getattr(api, "admin", None))
        photo = e["photo"]
        second_id = None
        album = e["style"] == "album"
        if not photo or album:
            p = db.profile(u)
            bars = db.graph_bars(
                dict(p, offset=e["offset"]), e["ts"], e["style"], through=e["id"]
            )
            args = (
                e["ticker"],
                D(e["before"]),
                D(e["after"]),
                bars,
                e["ts"],
                e["offset"],
            )
            if not photo:
                photo = render(
                    *args,
                    variant=e["art"] or 0,
                    style=e["style"],
                    currency=e["currency"],
                )
            if album:
                line = render(
                    *args[:3],
                    db.movement_bars(p, through=e["id"]),
                    *args[4:],
                    style="line",
                    currency=e["currency"],
                )
        db.mark(e, "sending")
        try:
            if album:
                result, second = send_pair(
                    api,
                    chat["id"],
                    photo,
                    line,
                    fields["caption"],
                    entities=fields.get("caption_entities"),
                )
                second_id = second["message_id"]
            else:
                result = api("sendPhoto", chat_id=chat["id"], photo=photo, **fields)
        except TelegramError as exc:
            if 400 <= exc.code < 500:
                db.mark(e, "failed")
                return "Цена сохранена. Публикация отклонена. Проверь права бота и нажми /retry."
            db.mark(e, "unknown")
            return (
                "Проверь канал и открой /resolve. Альбом мог быть опубликован."
                if album
                else "Неясно, доставлен ли пост. Проверь канал и открой /resolve."
            )
        if not result.get("message_id"):
            db.mark(e, "unknown")
            return "Telegram ещё не вернул ссылку. Проверь канал и открой /resolve."
        url = link_for(chat, result["message_id"])
        db.mark(
            e,
            "pin" if e["pin_id"] else "done",
            url,
            (result.get("photo") or [{}])[-1],
            second_id,
        )
        e = db.latest(u)
    if e["pin_id"]:
        try:
            update_pin(api, bot_id, db, e)
        except (TelegramError, Issue) as err:
            reason = (
                str(err) if isinstance(err, Issue) else "Проверь права редактирования."
            )
            return (
                "Пост опубликован · "
                + e["url"]
                + "\nСвязанный пост не обновлён. "
                + reason
                + " Повторить только правку — /retry."
            )
    if e["url"].startswith("group/"):
        return "Опубликовано в группе."
    return (
        "Опубликовано · "
        + e["url"]
        + ("\nСвязанный пост обновлён." if e["pin_id"] else "")
    )


def post_number(e):
    if not e["url"] or not e["url"].startswith(
        ("https://t.me/", f"group/{abs(e['channel'] or 0)}/")
    ):
        raise Issue("Нет подтверждённой ссылки на пост.")
    number = e["url"].rsplit("/", 1)[-1]
    if not number.isdigit() or int(number) < 1:
        raise Issue("Не могу проверить номер поста.")
    return int(number)


def owned_post(api, bot_id, db, u, nonce):
    e = db.one("SELECT * FROM moves WHERE uid=? AND nonce=?", u, nonce)
    ch = db.link(u, "channel")
    if (
        not e
        or not ch
        or e["channel"] != ch["chat"]
        or e["state"] not in ("done", "pin")
    ):
        raise Issue("Пост недоступен. Проверь историю.")
    chat = inspect(api, bot_id, u, ch["chat"], "channel")
    post_number(e)
    return e, chat


def set_reason(api, bot_id, db, u, nonce, reason):
    e, _ = owned_post(api, bot_id, db, u, nonce)
    fields = caption_fields(
        dict(e, reason=reason, public=bool(reason)), getattr(api, "admin", None)
    )
    if units(fields["caption"]) > 1024:
        raise Issue("Слишком длинная причина.")
    try:
        api(
            "editMessageCaption",
            chat_id=e["channel"],
            message_id=post_number(e),
            **fields,
        )
    except TelegramError as exc:
        if not exc.unchanged:
            raise
    with db.conn:
        db.q(
            "UPDATE moves SET reason=?,public=? WHERE uid=? AND nonce=?",
            (reason or e["reason"], int(bool(reason)), u, nonce),
        )
        db.clear(u)


def delete_latest(api, bot_id, db, u, nonce):
    e, _ = owned_post(api, bot_id, db, u, nonce)
    if db.latest(u)["nonce"] != nonce:
        raise Issue("Отменить можно только последнее изменение цены.")
    pin = db.link(u, "pin")
    if pin and (e["pin_chat"], e["pin_id"]) != (pin["chat"], pin["pin"]):
        raise Issue("Привязка изменилась. Проверь настройки перед удалением.")
    prev = db.one(
        "SELECT * FROM moves WHERE uid=? AND id<? ORDER BY id DESC LIMIT 1", u, e["id"]
    )
    restore = prev and prev["channel"] == e["channel"] and prev["url"] and prev["photo"]
    if pin:
        inspect(api, bot_id, u, pin["chat"], "pin")
        if not pin["direct"] and (
            not restore
            or prev["pin_id"] != pin["pin"]
            or prev["pin_chat"] != pin["chat"]
        ):
            raise Issue(
                "Сначала отключи закреп в настройках, чтобы не оставить битую ссылку."
            )
    if time.time() - e["ts"] >= 48 * 3600:
        raise Issue("Для удаления через бота прошло больше 48 часов.")
    try:
        if e["style"] == "album":
            if not e["second_id"] or e["second_id"] == post_number(e):
                raise Issue("Не подтверждены обе фотографии. Ничего не удалено.")
            if not api(
                "deleteMessages",
                chat_id=e["channel"],
                message_ids=[post_number(e), e["second_id"]],
            ):
                raise Issue("Telegram не подтвердил удаление альбома. Цена сохранена.")
        elif not api("deleteMessage", chat_id=e["channel"], message_id=post_number(e)):
            raise Issue("Telegram не подтвердил удаление. Цена сохранена.")
    except TelegramError as exc:
        if e["style"] == "album" or not exc.missing:
            raise Issue(
                "Не удалось подтвердить удаление. Проверь канал и повтори. Цена сохранена."
            )
    db.rollback_latest(e)
    if not pin:
        return
    if restore:
        with db.conn:
            db.q(
                "UPDATE moves SET state='pin',pin_chat=?,pin_id=? WHERE uid=? AND nonce=?",
                (pin["chat"], pin["pin"], u, prev["nonce"]),
            )
    try:
        restore_card(api, bot_id, db, u)
    except (Issue, TelegramError):
        raise Issue(
            "Пост удалён, цена восстановлена. Для обновления связанного поста нажми /retry."
        )


def restore_card(api, bot_id, db, u):
    pin = db.link(u, "pin")
    if not pin:
        return
    last = db.latest(u)
    if last and last["state"] == "pin":
        return update_pin(api, bot_id, db, last)
    if not pin["direct"]:
        return
    ch = db.link(u, "channel")
    chat = inspect(api, bot_id, u, ch["chat"], "channel")
    personal = inspect(api, bot_id, u, pin["chat"], "pin")
    p = db.profile(u)
    now = int(time.time())
    price = D(p["price"])
    url = "https://t.me/" + chat["username"] if chat.get("username") else None
    if not url:
        raise Issue("Для начальной карточки нужна ссылка на канал.")
    bars = db.graph_bars(p, now, p["style"])
    photo = render(
        p["ticker"],
        price,
        price,
        bars,
        now,
        p["offset"],
        style=p["style"],
        currency=p["currency"],
    )
    line = "$" + p["ticker"] + " · " + fmt(price)
    fixed_card(api, db, personal, pin, photo, line, url)
    with db.conn:
        db.q(
            "UPDATE links SET marker=?, last_url=? WHERE uid=? AND role='pin'",
            (line, url, u),
        )
