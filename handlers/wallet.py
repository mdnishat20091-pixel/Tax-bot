"""User side: deposit (manual, admin approves), buy a plan, see balance and history."""
import re
from datetime import timedelta

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select

from database import session_scope
from keyboards.kb import btn, grid, kb, main_menu, nav
from middleware.auth import ALL_PERMS, RequirePerm
from models import Deposit, PaymentMethod, Plan, WalletTx, utcnow
from services import wallet as svc
from utils import replyui
from utils.money import money, parse_amount, signed
from utils.ui import dt, esc, head, show

router = Router()
router.message.middleware(RequirePerm("wallet"))
router.callback_query.middleware(RequirePerm("wallet"))

MAX_PENDING = 3
PRESETS = (100, 200, 500, 1000, 2000, 5000)


def _trx_prompt(amt) -> str:
    return (head("🔑", "Deposit", "Transaction ID") + f"Amount: <b>{money(amt)}</b>\n\n"
            "Now send the <b>Transaction ID (TrxID)</b> of your payment.")


class Dep(StatesGroup):
    amount = State()
    trx = State()


async def _home(ev):
    u = ev.from_user
    async with session_scope() as s:
        wu = await svc.get_or_create(s, u.id, u.username or "", u.full_name or "")
        text = (head("💰", "Wallet & Plans") +
                f"💵 Balance: <b>{money(wu.balance)}</b>\n{svc.plan_line(wu)}\n\n" +
                ("✅ All bot features are unlocked while your plan is active." if svc.is_active(wu)
                 else "💡 Deposit money, then buy a plan to use the bot."))
    await show(ev, text, kb([btn("💰 Deposit", "wl:dep"), btn("📦 Buy Plan", "wl:plans")],
                            [btn("🧾 History", "wl:hist")], nav()))


@router.callback_query(F.data == "wl")
async def wl_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await _home(cb)


# ---------------- deposit ----------------
@router.callback_query(F.data == "wl:dep")
async def dep_methods(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with session_scope() as s:
        methods = (await s.scalars(select(PaymentMethod).where(PaymentMethod.is_active.is_(True))
                                   .order_by(PaymentMethod.id))).all()
    if not methods:
        await show(cb, head("💰", "Deposit") + "Deposits are not available yet. Please contact the admin.",
                   kb(nav("wl")))
        return
    buttons = [btn(f"🏦 {m.name}", f"wl:dm:{m.id}") for m in methods]
    await show(cb, head("💰", "Deposit", "Choose how you will pay"), kb(*grid(buttons), nav("wl")))


@router.callback_query(F.data.startswith("wl:dm:"))
async def dep_method(cb: CallbackQuery, state: FSMContext):
    mid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        m = await s.get(PaymentMethod, mid)
    if not m or not m.is_active:
        await cb.answer("⚠️ This payment method is not available.", show_alert=True)
        return
    await state.set_state(Dep.amount)
    await state.update_data(mid=mid)
    await show(cb, head("💰", "Deposit", m.name) + f"{esc(m.details)}\n\n"
               "1️⃣ Send the money as shown above.\n"
               "2️⃣ Tap the <b>amount</b> you sent, or type a different one (e.g. <code>750</code>).",
               kb(*grid([btn(money(p), f"wl:da:{p}") for p in PRESETS], 3), [btn("✖️ Cancel", "wl")]))


@router.callback_query(F.data.startswith("wl:da:"))
async def dep_amount_button(cb: CallbackQuery, state: FSMContext):
    amt = parse_amount(cb.data.split(":")[2])
    if amt is None or "mid" not in await state.get_data():
        await cb.answer("⚠️ Please start the deposit again.", show_alert=True)
        return
    await state.update_data(amount=str(amt))
    await state.set_state(Dep.trx)
    await show(cb, _trx_prompt(amt), kb([btn("✖️ Cancel", "wl")]))


@router.message(StateFilter(Dep.amount))
async def dep_amount(m: Message, state: FSMContext):
    amt = parse_amount(m.text)
    if amt is None:
        await m.answer("⚠️ Send a valid amount, numbers only (e.g. <code>500</code> or <code>120.50</code>).")
        return
    await state.update_data(amount=str(amt))
    await state.set_state(Dep.trx)
    await m.answer(_trx_prompt(amt), reply_markup=kb([btn("✖️ Cancel", "wl")]))


@router.message(StateFilter(Dep.trx))
async def dep_trx(m: Message, state: FSMContext):
    trx = (m.text or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{4,64}", trx):
        await m.answer("⚠️ Invalid TrxID. Use 4–64 letters/numbers, no spaces.")
        return
    data = await state.get_data()
    u = m.from_user
    amt = parse_amount(data.get("amount"))
    async with session_scope() as s:
        method = await s.get(PaymentMethod, data.get("mid"))
        if amt is None or not method:
            await state.clear()
            await m.answer("⚠️ Something changed. Please start the deposit again.", reply_markup=kb(nav("wl")))
            return
        if await s.scalar(select(Deposit.id).where(func.lower(Deposit.trx_id) == trx.lower(),
                                                   Deposit.status.in_(("pending", "approved")))):
            await m.answer("⚠️ This TrxID was already submitted. Send a different one or contact the admin.")
            return
        pending = await s.scalar(select(func.count()).select_from(Deposit).where(
            Deposit.user_id == u.id, Deposit.status == "pending"))
        if pending >= MAX_PENDING:
            await state.clear()
            await m.answer(f"⚠️ You already have {MAX_PENDING} pending deposits. Please wait for the admin to review them.",
                           reply_markup=kb(nav("wl")))
            return
        await svc.get_or_create(s, u.id, u.username or "", u.full_name or "")
        d = Deposit(user_id=u.id, method_name=method.name, amount=amt, trx_id=trx, status="pending")
        s.add(d)
        await s.flush()
        did, mname = d.id, method.name
    await state.clear()
    await m.answer(head("✅", "Deposit request sent", f"#{did}") +
                   f"🏦 {esc(mname)}\n💵 {money(amt)}\n🔑 <code>{esc(trx)}</code>\n\n"
                   "The admin will review it soon. You will get a message when it is approved.",
                   reply_markup=kb([btn("💰 Wallet", "wl")], nav()))
    who = f"{esc(u.full_name)} " + (f"@{esc(u.username)} " if u.username else "") + f"(<code>{u.id}</code>)"
    text = (head("💳", "New deposit request", f"#{did}") + f"👤 {who}\n🏦 {esc(mname)}\n"
            f"💵 <b>{money(amt)}</b>\n🔑 TrxID: <code>{esc(trx)}</code>")
    markup = kb([btn("✅ Approve", f"pa:da:{did}"), btn("❌ Reject", f"pa:dr:{did}")])
    for aid in await svc.admin_ids():
        try:
            with replyui.keep_inline():  # a notification must not replace the admin's keyboard
                await m.bot.send_message(aid, text, reply_markup=markup)
        except Exception:
            pass


# ---------------- plans ----------------
@router.callback_query(F.data == "wl:plans")
async def plans_list(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with session_scope() as s:
        plans = (await s.scalars(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.price))).all()
    text = head("📦", "Plans", "Pay from your wallet balance")
    text += "" if plans else "No plans are available yet. Please contact the admin."
    buttons = [btn(f"📦 {p.name} · {p.days}d · {money(p.price)}", f"wl:pb:{p.id}") for p in plans]
    await show(cb, text, kb(*grid(buttons), nav("wl")))


@router.callback_query(F.data.startswith("wl:pb:"))
async def plan_confirm(cb: CallbackQuery):
    pid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        plan = await s.get(Plan, pid)
        wu = await svc.get_or_create(s, cb.from_user.id, cb.from_user.username or "", cb.from_user.full_name or "")
        bal, exp, active = wu.balance, wu.plan_expires_at, svc.is_active(wu)
    if not plan or not plan.is_active:
        await show(cb, "⚠️ This plan is no longer available.", kb(nav("wl:plans")))
        return
    new_exp = (exp if active else utcnow()) + timedelta(days=plan.days)
    text = (head("📦", plan.name, "Confirm purchase") +
            f"🗓 Duration: <b>{plan.days} days</b>\n💵 Price: <b>{money(plan.price)}</b>\n"
            f"💰 Your balance: <b>{money(bal)}</b>\n")
    if bal < plan.price:
        text += f"\n⚠️ You need <b>{money(plan.price - bal)}</b> more. Deposit first."
        await show(cb, text, kb([btn("💰 Deposit", "wl:dep")], nav("wl:plans")))
        return
    text += (f"💰 Balance after: <b>{money(bal - plan.price)}</b>\n"
             f"⏳ Plan ends: <b>{dt(new_exp)} UTC</b>" + (" (added to your current plan)" if active else ""))
    await show(cb, text, kb([btn("✅ Buy now", f"wl:pc:{pid}"), btn("✖️ Cancel", "wl:plans")]))


@router.callback_query(F.data.startswith("wl:pc:"))
async def plan_buy(cb: CallbackQuery):
    ok, msg = await svc.buy_plan(cb.from_user.id, int(cb.data.split(":")[2]))
    if ok:  # the plan unlocks every feature: show the full menu right away
        await show(cb, head("✅", "Buy Plan") + msg, main_menu((ALL_PERMS - {"admin"}) | {"wallet"}))
    else:
        await show(cb, head("⚠️", "Buy Plan") + msg, kb([btn("💰 Wallet", "wl")], nav()))


# ---------------- history ----------------
@router.callback_query(F.data == "wl:hist")
async def history(cb: CallbackQuery):
    uid = cb.from_user.id
    async with session_scope() as s:
        txs = (await s.scalars(select(WalletTx).where(WalletTx.user_id == uid)
                               .order_by(WalletTx.id.desc()).limit(10))).all()
        deps = (await s.scalars(select(Deposit).where(Deposit.user_id == uid)
                                .order_by(Deposit.id.desc()).limit(5))).all()
    icon = {"pending": "🕓", "approved": "✅", "rejected": "❌"}
    text = head("🧾", "History")
    text += "<b>Deposits</b>\n" + ("\n".join(
        f"{icon.get(d.status, '•')} #{d.id} · {money(d.amount)} · {d.status}" for d in deps) or "—") + "\n\n"
    text += "<b>Wallet</b>\n" + ("\n".join(
        f"{signed(t.amount)} · {esc(t.kind)} · {esc(t.note)[:40]} · {dt(t.created_at)[:10]}" for t in txs) or "—")
    await show(cb, text, kb(nav("wl")))
