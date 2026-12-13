from decimal import localcontext, Decimal, InvalidOperation, ROUND_CEILING


def reserve_budget(db, job_id, amount):
    if isinstance(amount, bool):
        raise ValueError("amount must be a positive finite USD amount no greater than 1")

    try:
        value = Decimal(str(amount))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("amount must be a positive finite USD amount no greater than 1") from None

    if not value.is_finite() or value <= 0 or value > 1:
        raise ValueError("amount must be a positive finite USD amount no greater than 1")

    if not db.in_transaction:
        raise ValueError("transaction required")
    with localcontext() as ctx:
        ctx.prec = max(28, len(value.as_tuple().digits) + 7)
        micro = max(1, int((value * 1_000_000).to_integral_value(rounding=ROUND_CEILING)))

    db.execute(
        "CREATE TABLE IF NOT EXISTS fal_budget "
        "(job_id TEXT PRIMARY KEY, micro INTEGER NOT NULL)"
    )

    if db.execute("SELECT 1 FROM fal_budget WHERE job_id = ?", (job_id,)).fetchone():
        return False

    total = db.execute("SELECT COALESCE(SUM(micro), 0) FROM fal_budget").fetchone()[0]
    if total + micro > 1_000_000:
        return False

    db.execute("INSERT INTO fal_budget (job_id, micro) VALUES (?, ?)", (job_id, micro))
    return True