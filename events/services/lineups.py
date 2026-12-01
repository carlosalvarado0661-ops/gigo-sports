from django.db.models import Q

from ..models import Match, MatchLineup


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


def refresh_entry_lineups(entry):
    """Update unplayed matches after a team's members change."""
    for m in (Match.objects.filter(Q(a1=entry) | Q(a2=entry) | Q(b1=entry) | Q(b2=entry), status=Match.SCHEDULED)
              .select_related('a1__division', 'a2__division', 'b1__division', 'b2__division')):
        snapshot_lineup(m)


def rename_player(user, name):
    """Show a player's new name on their matches. Who played is the account, which never changes."""
    MatchLineup.objects.filter(user=user).exclude(name=name).update(name=name)
