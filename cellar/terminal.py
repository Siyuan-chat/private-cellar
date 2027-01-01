"""Local Owner adapter. No approval from pipes, flags or client callbacks."""

from .identity import canonical, require


def review(service, owner, operation, terminal):
    require(terminal.isatty())
    view = service.inspect(owner, operation)
    terminal.write(
        canonical(view)
        + "\nCheck source, slots and counts. Changes are permanent. approve_execute / reject / cancel?\n"
    )
    terminal.flush()
    action = terminal.readline().strip()
    return service.decide(
        owner, view, action if action in ("approve_execute", "reject") else "cancel"
    )


def pair(service, owner, scopes, terminal):
    require(terminal.isatty())
    offer = service.offer(owner, scopes)
    terminal.write(canonical(vars(offer)) + "\nType pair to allow this client.\n")
    terminal.flush()
    require(terminal.readline().strip() == "pair")
    return service.authorize(owner, offer)
