from services.validator import is_valid, dedupe


def round_robin(pages_by_site: dict[str, list], page_size: int = 5) -> tuple[list, dict]:
    queues = {s: [v for v in vids if is_valid(v)] for s, vids in pages_by_site.items()}
    out, sites = [], [s for s, q in queues.items() if q]
    while len(out) < page_size and any(queues[s] for s in sites):
        for s in sites:
            if len(out) >= page_size:
                break
            if queues[s]:
                out.append(queues[s].pop(0))
    return dedupe(out)[:page_size], {}
