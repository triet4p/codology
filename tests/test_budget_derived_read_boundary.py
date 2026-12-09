    FunctionReadProvider,
    FunctionReadSession,
    _raw_set(
        world.database,
        "UPDATE budget_doc SET avail_after_minor = 'corrupt' WHERE budget_key = 'B-1'",
    )
    _raw_set(
        database, "UPDATE budget_doc SET avail_after_minor = 'corrupt' WHERE budget_key = 'B-1'"
    )