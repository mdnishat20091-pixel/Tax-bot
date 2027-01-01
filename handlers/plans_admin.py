"""Admin panel: plans, deposit requests, users (balance / plan), payment methods."""
import re

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select

from database import session_scope
from keyboards.kb import btn, confirm, grid, kb, main_menu, nav
from middleware.auth import ALL_PERMS, RequirePerm
from models import Deposit, PaymentMethod, Plan, WalletTx, WalletUser, utcnow
from services import wallet as svc
from utils import replyui
from utils.money import money, parse_amount, signed
from utils.ui import dt, esc, head, short, show

router = Router()
router.message.middleware(RequirePerm("admin"))
router.callback_query.middleware(RequirePerm("admin"))


class PlanAdd(StatesGroup):
    name = State()
    days = State()
    price = State()


class PlanEdit(StatesGroup):
    value = State()


class PmAdd(StatesGroup):
    name = State()
    details = State()


class PmEdit(StatesGroup):
    value = State()


class UserFind(StatesGroup):
    query = State()


class BalAdj(StatesGroup):
    amount = State()


async def _tell(bot, uid: int, text: str) -> None:
    try:
        with replyui.keep_inline():  # a notification must not replace the user's keyboard
            await bot.send_message(uid, text, reply_markup=kb([btn("💰 Wallet & Plans", "wl")]))
    except Exception:
        pass


def _cancel(back: str):
    return kb([btn("✖️ Cancel", back)])


# ===================== panel home =====================
@router.callback_query(F.data == "pa")
async def pa_home(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    now = utcnow()
    async with session_scope() as s:
        pending = await s.scalar(select(func.count()).select_from(Deposit).where(Deposit.status == "pending"))
        users = await s.scalar(select(func.count()).select_from(WalletUser))
        active = await s.scalar(select(func.count()).select_from(WalletUser).where(WalletUser.plan_expires_at > now))
        total = await s.scalar(select(func.coalesce(func.sum(WalletUser.balance), 0)))
    text = (head("💳", "Plans & Deposits", "Admin panel") +
            f"🕓 Pending deposits: <b>{pending}</b>\n👥 Wallet users: <b>{users}</b>\n"
            f"💎 Active plans: <b>{active}</b>\n💰 Total user balance: <b>{money(total)}</b>")
    await show(cb, text, kb([btn("📦 Plans", "pa:pl"), btn(f"💳 Deposits ({pending})", "pa:dp")],
                            [btn("👥 Users", "pa:us"), btn("🏦 Payment Methods", "pa:pm")], nav()))


# ===================== plans =====================
def _plan_view(p):
    text = (head("📦", p.name, "Plan") + f"🗓 Duration: <b>{p.days} days</b>\n💵 Price: <b>{money(p.price)}</b>\n"
            f"📌 Status: <b>{'🟢 Active (users can buy)' if p.is_active else '⚪ Disabled'}</b>")
    markup = kb([btn("✏️ Name", f"pa:ple:{p.id}:name"), btn("✏️ Days", f"pa:ple:{p.id}:days"),
                 btn("✏️ Price", f"pa:ple:{p.id}:price")],
                [btn("⏸ Disable" if p.is_active else "▶️ Enable", f"pa:plt:{p.id}"), btn("🗑 Delete", f"pa:pld:{p.id}")],
                nav("pa:pl"))
    return text, markup


@router.callback_query(F.data == "pa:pl")
async def pl_list(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with session_scope() as s:
        plans = (await s.scalars(select(Plan).order_by(Plan.days, Plan.id))).all()
    text = head("📦", "Plans", f"{len(plans)} plan(s)") + ("" if plans else "No plans yet. Add one 👇")
    buttons = [btn(f"{'🟢' if p.is_active else '⚪'} {p.name} · {p.days}d · {money(p.price)}", f"pa:plv:{p.id}") for p in plans]
    await show(cb, text, kb([btn("➕ Add Plan", "pa:pla")], *grid(buttons), nav("pa")))


@router.callback_query(F.data.startswith("pa:plv:"))
async def pl_view(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with session_scope() as s:
        p = await s.get(Plan, int(cb.data.split(":")[2]))
    if not p:
        await show(cb, "⚠️ Plan not found.", kb(nav("pa:pl")))
        return
    await show(cb, *_plan_view(p))


@router.callback_query(F.data == "pa:pla")
async def pl_add(cb: CallbackQuery, state: FSMContext):
    await state.set_state(PlanAdd.name)
    await show(cb, head("📦", "New Plan · 1/3", "Name") + "Send the plan name (example: <code>7 Days</code>).", _cancel("pa:pl"))


@router.message(StateFilter(PlanAdd.name))
async def pl_add_name(m: Message, state: FSMContext):
    name = (m.text or "").strip()
    if not 1 <= len(name) <= 64:
        await m.answer("⚠️ Name must be 1–64 characters.")
        return
    await state.update_data(name=name)
    await state.set_state(PlanAdd.days)
    await m.answer(head("📦", "New Plan · 2/3", "Days") + "How many <b>days</b> does the plan last? (example: <code>7</code>)",
                   reply_markup=_cancel("pa:pl"))


@router.message(StateFilter(PlanAdd.days))
async def pl_add_days(m: Message, state: FSMContext):
    t = (m.text or "").strip()
    if not re.fullmatch(r"\d{1,4}", t) or not 1 <= int(t) <= 3650:
        await m.answer("⚠️ Send the number of days (1–3650).")
        return
    await state.update_data(days=int(t))
    await state.set_state(PlanAdd.price)
    await m.answer(head("📦", "New Plan · 3/3", "Price") + "Send the <b>price</b> (example: <code>300</code>).",
                   reply_markup=_cancel("pa:pl"))


@router.message(StateFilter(PlanAdd.price))
async def pl_add_price(m: Message, state: FSMContext):
    price = parse_amount(m.text)
    if price is None:
        await m.answer("⚠️ Send a valid price, numbers only.")
        return
    d = await state.get_data()
    async with session_scope() as s:
        p = Plan(name=d["name"], days=d["days"], price=price, is_active=True)
        s.add(p)
        await s.flush()
        view = _plan_view(p)
    await state.clear()
    await show(m, "✅ Plan created.\n\n" + view[0], view[1])


@router.callback_query(F.data.startswith("pa:plt:"))
async def pl_toggle(cb: CallbackQuery):
    async with session_scope() as s:
        p = await s.get(Plan, int(cb.data.split(":")[2]))
        if p:
            p.is_active = not p.is_active
            view = _plan_view(p)
    if not p:
        await show(cb, "⚠️ Plan not found.", kb(nav("pa:pl")))
        return
    await show(cb, *view)


@router.callback_query(F.data.startswith("pa:ple:"))
async def pl_edit(cb: CallbackQuery, state: FSMContext):
    _, _, pid, field = cb.data.split(":")
    await state.set_state(PlanEdit.value)
    await state.update_data(pid=int(pid), field=field)
    hint = {"name": "the new plan name", "days": "the new number of days", "price": "the new price"}[field]
    await show(cb, head("✏️", "Edit Plan") + f"Send {hint}.", _cancel(f"pa:plv:{pid}"))


@router.message(StateFilter(PlanEdit.value))
async def pl_edit_got(m: Message, state: FSMContext):
    d = await state.get_data()
    field, raw = d["field"], (m.text or "").strip()
    if field == "name":
        value = raw if 1 <= len(raw) <= 64 else None
    elif field == "days":
        value = int(raw) if re.fullmatch(r"\d{1,4}", raw) and 1 <= int(raw) <= 3650 else None
    else:
        value = parse_amount(raw)
    if value is None:
        await m.answer("⚠️ Invalid value. Try again.")
        return
    async with session_scope() as s:
        p = await s.get(Plan, d["pid"])
        if not p:
            await state.clear()
            await m.answer("⚠️ Plan not found.", reply_markup=kb(nav("pa:pl")))
            return
        setattr(p, field, value)
        view = _plan_view(p)
    await state.clear()
    await show(m, "✅ Updated.\n\n" + view[0], view[1])


@router.callback_query(F.data.startswith("pa:pld:"))
async def pl_delete_ask(cb: CallbackQuery):
    pid = cb.data.split(":")[2]
    await show(cb, head("🗑", "Delete Plan") + "Delete this plan? Users who already bought it keep their time.",
               confirm(f"pa:pldy:{pid}", f"pa:plv:{pid}", "🗑 Yes, delete"))


@router.callback_query(F.data.startswith("pa:pldy:"))
async def pl_delete(cb: CallbackQuery):
    async with session_scope() as s:
        p = await s.get(Plan, int(cb.data.split(":")[2]))
        if p:
            await s.delete(p)
    await show(cb, "✅ Plan deleted.", kb(nav("pa:pl")))


# ===================== deposits =====================
def _dep_view(d, who: str = ""):
    icon = {"pending": "🕓 Pending", "approved": "✅ Approved", "rejected": "❌ Rejected"}.get(d.status, d.status)
    text = (head("💳", f"Deposit #{d.id}", icon) + (f"👤 {who}\n" if who else f"👤 <code>{d.user_id}</code>\n") +
            f"🏦 {esc(d.method_name)}\n💵 <b>{money(d.amount)}</b>\n🔑 TrxID: <code>{esc(d.trx_id)}</code>\n"
            f"🕒 Requested: {dt(d.created_at)} UTC" + (f"\n✔️ Decided: {dt(d.decided_at)} UTC" if d.decided_at else ""))
    rows = []
    if d.status == "pending":
        rows.append([btn("✅ Approve", f"pa:da:{d.id}"), btn("❌ Reject", f"pa:dr:{d.id}")])
    rows.append(nav("pa:dp"))
    return text, kb(*rows)


async def _who(s, uid: int) -> str:
    wu = await s.scalar(select(WalletUser).where(WalletUser.user_id == uid))
    if not wu:
        return f"<code>{uid}</code>"
    return (f"{esc(wu.full_name)} " + (f"@{esc(wu.username)} " if wu.username else "") + f"(<code>{uid}</code>)").strip()


@router.callback_query(F.data == "pa:dp")
async def dp_list(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with session_scope() as s:
        items = (await s.scalars(select(Deposit).where(Deposit.status == "pending").order_by(Deposit.id))).all()
    text = head("💳", "Pending deposits", f"{len(items)} waiting") + ("" if items else "Nothing to review right now. ✅")
    buttons = [btn(f"🕓 #{d.id} · {money(d.amount)} · {d.user_id}", f"pa:dv:{d.id}") for d in items[:30]]
    await show(cb, text, kb(*grid(buttons), [btn("📜 Recent decisions", "pa:dh")], nav("pa")))


@router.callback_query(F.data == "pa:dh")
async def dp_recent(cb: CallbackQuery):
    async with session_scope() as s:
        items = (await s.scalars(select(Deposit).where(Deposit.status != "pending")
                                 .order_by(Deposit.id.desc()).limit(15))).all()
    icon = {"approved": "✅", "rejected": "❌"}
    text = head("📜", "Recent decisions", "Last 15") + ("" if items else "None yet.")
    buttons = [btn(f"{icon.get(d.status, '•')} #{d.id} · {money(d.amount)} · {d.user_id}", f"pa:dv:{d.id}") for d in items]
    await show(cb, text, kb(*grid(buttons), nav("pa:dp")))


@router.callback_query(F.data.startswith("pa:dv:"))
async def dp_view(cb: CallbackQuery):
    async with session_scope() as s:
        d = await s.get(Deposit, int(cb.data.split(":")[2]))
        who = await _who(s, d.user_id) if d else ""
    if not d:
        await show(cb, "⚠️ Deposit not found.", kb(nav("pa:dp")))
        return
    await show(cb, *_dep_view(d, who))


async def _decide(cb: CallbackQuery, approve: bool):
    did = int(cb.data.split(":")[2])
    async with session_scope() as s:
        d = await s.get(Deposit, did, with_for_update=True)
        if not d:
            await show(cb, "⚠️ Deposit not found.", kb(nav("pa:dp")))
            return
        if d.status != "pending":
            await cb.answer(f"Already {d.status}.", show_alert=True)
            return
        d.status = "approved" if approve else "rejected"
        d.decided_by, d.decided_at = cb.from_user.id, utcnow()
        uid, amt, balance = d.user_id, d.amount, None
        if approve:
            wu = await svc.get_or_create(s, uid, lock=True)
            await svc.credit(s, wu, amt, "deposit", f"Deposit #{d.id} · {d.method_name}")
            balance = wu.balance
        who = await _who(s, uid)
        view = _dep_view(d, who)
    await show(cb, *view)
    if approve:
        await _tell(cb.bot, uid, head("✅", "Deposit approved", f"#{did}") +
                    f"💵 {money(amt)} was added to your wallet.\n💰 Balance: <b>{money(balance)}</b>")
    else:
        await _tell(cb.bot, uid, head("❌", "Deposit rejected", f"#{did}") +
                    f"Your deposit of {money(amt)} was not approved. Please contact the admin.")


@router.callback_query(F.data.startswith("pa:da:"))
async def dp_approve(cb: CallbackQuery):
    await _decide(cb, True)


@router.callback_query(F.data.startswith("pa:dr:"))
async def dp_reject(cb: CallbackQuery):
    await _decide(cb, False)


# ===================== users =====================
def _user_view(wu):
    text = (head("👤", wu.full_name or f"User {wu.user_id}", "Wallet user") +
            f"🆔 <code>{wu.user_id}</code>" + (f"  @{esc(wu.username)}" if wu.username else "") + "\n"
            f"💵 Balance: <b>{money(wu.balance)}</b>\n{svc.plan_line(wu)}\n🗓 Joined: {dt(wu.created_at)} UTC")
    u = wu.user_id
    markup = kb([btn("➕ Add balance", f"pa:ub:{u}:add"), btn("➖ Deduct", f"pa:ub:{u}:sub")],
                [btn("🎁 Give plan", f"pa:ug:{u}"), btn("⛔ Revoke plan", f"pa:ur:{u}")],
                [btn("🧾 History", f"pa:uh:{u}")], nav("pa:us"))
    return text, markup


async def _user_screen(ev, uid: int, prefix: str = ""):
    async with session_scope() as s:
        wu = await s.scalar(select(WalletUser).where(WalletUser.user_id == uid))
        view = _user_view(wu) if wu else None
    if not view:
        await show(ev, "⚠️ User not found.", kb(nav("pa:us")))
        return
    await show(ev, prefix + view[0], view[1])


@router.callback_query(F.data == "pa:us")
async def us_list(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with session_scope() as s:
        users = (await s.scalars(select(WalletUser).order_by(WalletUser.id.desc()).limit(20))).all()
    text = head("👥", "Users", "Latest 20") + ("" if users else "No wallet users yet.")
    buttons = [btn(f"{'💎' if svc.is_active(w) else '▫️'} {short(w.full_name or w.username or w.user_id, 16)} · {money(w.balance)}",
                   f"pa:uv:{w.user_id}") for w in users]
    await show(cb, text, kb([btn("🔎 Find user", "pa:uf")], *grid(buttons), nav("pa")))


@router.callback_query(F.data == "pa:uf")
async def us_find(cb: CallbackQuery, state: FSMContext):
    await state.set_state(UserFind.query)
    await show(cb, head("🔎", "Find user") + "Send the user's <b>Telegram ID</b> (numbers) or <b>@username</b>.",
               _cancel("pa:us"))


@router.message(StateFilter(UserFind.query))
async def us_find_got(m: Message, state: FSMContext):
    q = (m.text or "").strip().lstrip("@").lower()
    if not q:
        await m.answer("⚠️ Send a Telegram ID or @username.")
        return
    async with session_scope() as s:
        if q.isdigit():
            wu = await svc.get_or_create(s, int(q))  # lets you prepare a user who never opened the bot
        else:
            wu = await s.scalar(select(WalletUser).where(WalletUser.username == q))
        uid = wu.user_id if wu else None
    await state.clear()
    if uid is None:
        await m.answer("⚠️ No user with that username. They must open the bot once, or use their numeric ID.",
                       reply_markup=kb(nav("pa:us")))
        return
    await _user_screen(m, uid)


@router.callback_query(F.data.startswith("pa:uv:"))
async def us_view(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await _user_screen(cb, int(cb.data.split(":")[2]))


@router.callback_query(F.data.startswith("pa:ub:"))
async def us_adjust(cb: CallbackQuery, state: FSMContext):
    _, _, uid, mode = cb.data.split(":")
    await state.set_state(BalAdj.amount)
    await state.update_data(uid=int(uid), mode=mode)
    await show(cb, head("💵", "Add balance" if mode == "add" else "Deduct balance") +
               "Send the amount (numbers only).", _cancel(f"pa:uv:{uid}"))


@router.message(StateFilter(BalAdj.amount))
async def us_adjust_got(m: Message, state: FSMContext):
    amt = parse_amount(m.text)
    if amt is None:
        await m.answer("⚠️ Send a valid amount, numbers only.")
        return
    d = await state.get_data()
    uid, add = d["uid"], d["mode"] == "add"
    async with session_scope() as s:
        wu = await svc.get_or_create(s, uid, lock=True)
        if not add and wu.balance < amt:
            await m.answer(f"⚠️ Balance is only {money(wu.balance)}.")
            return
        await svc.credit(s, wu, amt if add else -amt, "adjust", f"by admin {m.from_user.id}")
        balance = wu.balance
    await state.clear()
    await _tell(m.bot, uid, head("💵", "Wallet updated") + f"{'Added' if add else 'Deducted'}: <b>{money(amt)}</b>\n"
                f"💰 Balance: <b>{money(balance)}</b>")
    await _user_screen(m, uid, "✅ Done.\n\n")


@router.callback_query(F.data.startswith("pa:ug:"))
async def us_give(cb: CallbackQuery):
    uid = cb.data.split(":")[2]
    async with session_scope() as s:
        plans = (await s.scalars(select(Plan).order_by(Plan.days, Plan.id))).all()
    text = head("🎁", "Give plan", "Free of charge") + ("Choose a plan:" if plans else "No plans yet. Create one first.")
    buttons = [btn(f"{p.name} · {p.days}d", f"pa:ugp:{uid}:{p.id}") for p in plans]
    await show(cb, text, kb(*grid(buttons), nav(f"pa:uv:{uid}")))


@router.callback_query(F.data.startswith("pa:ugp:"))
async def us_give_plan(cb: CallbackQuery):
    _, _, uid, pid = cb.data.split(":")
    ok, msg = await svc.grant_plan(int(uid), int(pid), cb.from_user.id)
    if not ok:
        await show(cb, msg, kb(nav(f"pa:uv:{uid}")))
        return
    try:  # tell the user and unlock their keyboard
        await cb.bot.send_message(int(uid), head("🎁", "Plan activated") + esc(msg),
                                  reply_markup=main_menu((ALL_PERMS - {"admin"}) | {"wallet"}))
    except Exception:
        pass
    await _user_screen(cb, int(uid), "✅ Plan given.\n\n")


@router.callback_query(F.data.startswith("pa:ur:"))
async def us_revoke_ask(cb: CallbackQuery):
    uid = cb.data.split(":")[2]
    await show(cb, head("⛔", "Revoke plan") + "End this user's plan now? Their running tasks will be paused.",
               confirm(f"pa:ury:{uid}", f"pa:uv:{uid}", "⛔ Yes, revoke"))


@router.callback_query(F.data.startswith("pa:ury:"))
async def us_revoke(cb: CallbackQuery):
    uid = int(cb.data.split(":")[2])
    await svc.revoke_plan(uid)
    await _user_screen(cb, uid, "✅ Plan revoked.\n\n")


@router.callback_query(F.data.startswith("pa:uh:"))
async def us_history(cb: CallbackQuery):
    uid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        txs = (await s.scalars(select(WalletTx).where(WalletTx.user_id == uid)
                               .order_by(WalletTx.id.desc()).limit(12))).all()
    text = head("🧾", "User history", f"{uid}") + ("\n".join(
        f"{signed(t.amount)} · {esc(t.kind)} · {esc(t.note)[:40]} · {dt(t.created_at)[:10]}" for t in txs) or "—")
    await show(cb, text, kb(nav(f"pa:uv:{uid}")))


# ===================== payment methods =====================
def _pm_view(m):
    text = (head("🏦", m.name, "Payment method") + f"{esc(m.details) or '—'}\n\n"
            f"📌 Status: <b>{'🟢 Active (users can deposit)' if m.is_active else '⚪ Disabled'}</b>")
    markup = kb([btn("✏️ Name", f"pa:pme:{m.id}:name"), btn("✏️ Details", f"pa:pme:{m.id}:details")],
                [btn("⏸ Disable" if m.is_active else "▶️ Enable", f"pa:pmt:{m.id}"), btn("🗑 Delete", f"pa:pmd:{m.id}")],
                nav("pa:pm"))
    return text, markup


@router.callback_query(F.data == "pa:pm")
async def pm_list(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with session_scope() as s:
        items = (await s.scalars(select(PaymentMethod).order_by(PaymentMethod.id))).all()
    text = head("🏦", "Payment Methods", f"{len(items)} method(s)") + ("" if items else "None yet. Add one 👇")
    buttons = [btn(f"{'🟢' if m.is_active else '⚪'} {m.name}", f"pa:pmv:{m.id}") for m in items]
    await show(cb, text, kb([btn("➕ Add Method", "pa:pma")], *grid(buttons), nav("pa")))


@router.callback_query(F.data.startswith("pa:pmv:"))
async def pm_view(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with session_scope() as s:
        m = await s.get(PaymentMethod, int(cb.data.split(":")[2]))
    if not m:
        await show(cb, "⚠️ Method not found.", kb(nav("pa:pm")))
        return
    await show(cb, *_pm_view(m))


@router.callback_query(F.data == "pa:pma")
async def pm_add(cb: CallbackQuery, state: FSMContext):
    await state.set_state(PmAdd.name)
    await show(cb, head("🏦", "New Method · 1/2", "Name") + "Send the method name (example: <code>bKash</code>).",
               _cancel("pa:pm"))


@router.message(StateFilter(PmAdd.name))
async def pm_add_name(m: Message, state: FSMContext):
    name = (m.text or "").strip()
    if not 1 <= len(name) <= 64:
        await m.answer("⚠️ Name must be 1–64 characters.")
        return
    await state.update_data(name=name)
    await state.set_state(PmAdd.details)
    await m.answer(head("🏦", "New Method · 2/2", "Details") +
                   "Send the payment details users will see: where to send money (number/address) and any instruction.",
                   reply_markup=_cancel("pa:pm"))


@router.message(StateFilter(PmAdd.details))
async def pm_add_details(m: Message, state: FSMContext):
    details = (m.text or "").strip()
    if not 1 <= len(details) <= 1000:
        await m.answer("⚠️ Details must be 1–1000 characters.")
        return
    d = await state.get_data()
    async with session_scope() as s:
        pm = PaymentMethod(name=d["name"], details=details, is_active=True)
        s.add(pm)
        await s.flush()
        view = _pm_view(pm)
    await state.clear()
    await show(m, "✅ Method added.\n\n" + view[0], view[1])


@router.callback_query(F.data.startswith("pa:pmt:"))
async def pm_toggle(cb: CallbackQuery):
    async with session_scope() as s:
        pm = await s.get(PaymentMethod, int(cb.data.split(":")[2]))
        if pm:
            pm.is_active = not pm.is_active
            view = _pm_view(pm)
    if not pm:
        await show(cb, "⚠️ Method not found.", kb(nav("pa:pm")))
        return
    await show(cb, *view)


@router.callback_query(F.data.startswith("pa:pme:"))
async def pm_edit(cb: CallbackQuery, state: FSMContext):
    _, _, mid, field = cb.data.split(":")
    await state.set_state(PmEdit.value)
    await state.update_data(mid=int(mid), field=field)
    await show(cb, head("✏️", "Edit Method") + f"Send the new {'name' if field == 'name' else 'payment details'}.",
               _cancel(f"pa:pmv:{mid}"))


@router.message(StateFilter(PmEdit.value))
async def pm_edit_got(m: Message, state: FSMContext):
    d = await state.get_data()
    value = (m.text or "").strip()
    limit = 64 if d["field"] == "name" else 1000
    if not 1 <= len(value) <= limit:
        await m.answer(f"⚠️ Must be 1–{limit} characters.")
        return
    async with session_scope() as s:
        pm = await s.get(PaymentMethod, d["mid"])
        if not pm:
            await state.clear()
            await m.answer("⚠️ Method not found.", reply_markup=kb(nav("pa:pm")))
            return
        setattr(pm, d["field"], value)
        view = _pm_view(pm)
    await state.clear()
    await show(m, "✅ Updated.\n\n" + view[0], view[1])


@router.callback_query(F.data.startswith("pa:pmd:"))
async def pm_delete_ask(cb: CallbackQuery):
    mid = cb.data.split(":")[2]
    await show(cb, head("🗑", "Delete Method") + "Delete this payment method? Old deposits keep their record.",
               confirm(f"pa:pmdy:{mid}", f"pa:pmv:{mid}", "🗑 Yes, delete"))


@router.callback_query(F.data.startswith("pa:pmdy:"))
async def pm_delete(cb: CallbackQuery):
    async with session_scope() as s:
        pm = await s.get(PaymentMethod, int(cb.data.split(":")[2]))
        if pm:
            await s.delete(pm)
    await show(cb, "✅ Method deleted.", kb(nav("pa:pm")))
