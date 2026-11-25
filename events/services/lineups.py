from ..models import MatchLineup


def snapshot_lineup(match, force=False):
    """Record who is playing. Done matches keep their original lineup."""
    if match.is_done and not force:
        return
    match.lineup.all().delete()
    rows = []
    for side in ('A', 'B'):
        for entry in match.side_entries(side):
            for user, name in entry.people():
                rows.append(MatchLineup(match=match, side=side, entry=entry, user=user, name=name))
    MatchLineup.objects.bulk_create(rows)
