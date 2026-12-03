import re
import secrets
from datetime import datetime, timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.text import slugify

from competition.standings import DEFAULT_TIEBREAKERS

from users.models import display_name_for

User = settings.AUTH_USER_MODEL

CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'  # no 0/O/1/I confusion


def new_join_code(length=6):
    return ''.join(secrets.choice(CODE_ALPHABET) for _ in range(length))


class Sport(models.Model):
    """A sport on the opening picker. Add more in Django Admin.

    Scheduling and scoring are built for doubles games decided by one score,
    so a sport with sets or larger teams needs that logic first.
    """
    name = models.CharField(max_length=40, unique=True)
    slug = models.SlugField(max_length=40, unique=True)
    tagline = models.CharField(max_length=80, blank=True)
    icon = models.CharField(max_length=20, choices=[('paddle', 'Paddle'), ('ball', 'Ball')], default='ball')
    order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True, help_text='Shown on the sport picker.')

    class Meta:
        ordering = ['order', 'name']

    def __str__(self):
        return self.name

    @classmethod
    def default(cls):
        return cls.objects.filter(is_active=True).first() or cls.objects.get_or_create(
            slug='pickleball', defaults={'name': 'Pickleball', 'icon': 'paddle'})[0]


class City(models.Model):
    """A city GIGO Sports serves. Discover filters events by the city of their venue.

    The coordinates are only used to pick the nearest city for "Use my location";
    nothing about the visitor's own position is stored.
    """
    name = models.CharField(max_length=60)
    state = models.CharField(max_length=2, help_text='Two-letter state, e.g. TX.')
    slug = models.SlugField(max_length=70, unique=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    is_active = models.BooleanField(default=True, help_text='Offered in the city list.')

    PILOT_SLUG = 'waco-tx'

    class Meta:
        ordering = ['name', 'state']
        verbose_name_plural = 'cities'
        constraints = [models.UniqueConstraint(fields=['name', 'state'], name='unique_city_state')]

    def __str__(self):
        return self.label

    @property
    def label(self):
        return f'{self.name}, {self.state}'

    @classmethod
    def pilot(cls):
        return cls.objects.get_or_create(slug=cls.PILOT_SLUG, defaults={
            'name': 'Waco', 'state': 'TX', 'latitude': '31.549333', 'longitude': '-97.146670'})[0]

    @classmethod
    def named_in(cls, address):
        """The active city an address names as "City, ST", if exactly one does."""
        text = ' '.join((address or '').split()).casefold()
        if not text:
            return None
        found = [c for c in cls.objects.filter(is_active=True)
                 if re.search(rf'(^|,)\s*{re.escape(c.name.casefold())}\s*,\s*{re.escape(c.state.casefold())}\b', text)]
        return found[0] if len(found) == 1 else None


class Club(models.Model):
    """An organization that hosts events. Its events may be played at other venues."""
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    city = models.ForeignKey(City, on_delete=models.PROTECT, related_name='clubs')
    address = models.CharField(max_length=200, blank=True, help_text='The club’s own facility, if it has one.')
    about = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    PILOT_SLUG = 'waco-regional'

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('events:club', args=[self.slug])

    @classmethod
    def default(cls):
        """The pilot club: events created without a host club belong to it, as events without a sport get the default sport."""
        return cls.objects.filter(slug=cls.PILOT_SLUG).first() or cls.objects.get_or_create(
            slug=cls.PILOT_SLUG, defaults={'name': 'Waco Regional Tennis & Fitness Center', 'city': City.pilot(),
                                           'address': '900 Lake Shore Dr, Waco, TX 76708'})[0]


def default_tiebreakers():
    return list(DEFAULT_TIEBREAKERS['record'])


class Event(models.Model):
    KIND_LEAGUE, KIND_TOURNAMENT = 'league', 'tournament'
    KIND_CHOICES = [(KIND_LEAGUE, 'League (multiweek)'), (KIND_TOURNAMENT, 'Tournament')]
    VIS_PUBLIC, VIS_PRIVATE = 'public', 'private'
    VISIBILITY_CHOICES = [(VIS_PUBLIC, 'Public — listed for everyone'),
                          (VIS_PRIVATE, 'Private — invitation, roster and staff only')]
    STATUS_DRAFT, STATUS_UPCOMING, STATUS_LIVE, STATUS_COMPLETED = 'draft', 'upcoming', 'live', 'completed'
    STATUS_CHOICES = [(STATUS_DRAFT, 'Draft (hidden)'), (STATUS_UPCOMING, 'Upcoming'),
                      (STATUS_LIVE, 'Live / in progress'), (STATUS_COMPLETED, 'Completed')]
    REG_OPEN, REG_CLOSED = 'open', 'closed'
    REG_CHOICES = [(REG_OPEN, 'Open'), (REG_CLOSED, 'Closed')]
    BASIS_CHOICES = [('record', 'Win-loss record'), ('wins', 'Most wins'), ('points', 'Total points scored')]
    # Kinds with round-robin or league play. Pure single elimination would have no standings.
    STANDINGS_KINDS = (KIND_LEAGUE, KIND_TOURNAMENT)

    sport = models.ForeignKey(Sport, on_delete=models.PROTECT, related_name='events')
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default=KIND_LEAGUE)
    host_club = models.ForeignKey(Club, on_delete=models.PROTECT, related_name='events',
                                  help_text='The club running the event. It can play at another venue.')
    venue = models.CharField(max_length=120, help_text='Where it is played.')
    address = models.CharField(max_length=200, blank=True)
    city = models.ForeignKey(City, on_delete=models.PROTECT, null=True, blank=True, related_name='events',
                             verbose_name='venue city',
                             help_text='The city of the venue. Discover lists the event under this city.')
    description = models.TextField(blank=True)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    visibility = models.CharField(max_length=10, choices=VISIBILITY_CHOICES, default=VIS_PUBLIC)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_UPCOMING)
    registration_status = models.CharField(max_length=8, choices=REG_CHOICES, default=REG_OPEN)
    join_code = models.CharField(max_length=8, unique=True, default=new_join_code)
    director = models.ForeignKey(User, on_delete=models.PROTECT, related_name='directed_events')
    player_scoring = models.BooleanField(
        default=False, help_text='Let players submit scores for their own matches.')
    ranking_basis = models.CharField(max_length=10, choices=BASIS_CHOICES, default='record')
    tiebreakers = models.JSONField(default=default_tiebreakers, blank=True)      # see competition/standings.py
    forfeit_points = models.PositiveSmallIntegerField(
        default=11, help_text='Points credited to the winner of a forfeit (loser gets 0).')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['start_date', 'name']

    def __str__(self):
        return self.name

    RESERVED_SLUGS = ('new', 'start', 'requests')      # pages under /organize/

    def save(self, *args, **kwargs):
        fields = kwargs.get('update_fields')
        locked = ('ranking_basis', 'tiebreakers', 'forfeit_points')      # they decide the standings
        if self.pk and (fields is None or set(locked) & set(fields)):
            old = Event.objects.filter(pk=self.pk).values_list(*locked).first()
            if old and old != tuple(getattr(self, f) for f in locked) and self.ranking_locked:
                raise ValidationError('Ranking rules are locked because play has started.')
        if self.sport_id is None:
            self.sport = Sport.default()
        if self.host_club_id is None:
            self.host_club = Club.default()
        if self.city_id is None and self._state.adding:
            self.city = City.named_in(self.address)      # only when the address itself names the city
        if not self.slug:
            base = slugify(self.name)[:120] or 'event'
            slug, n = base, 2
            while slug in self.RESERVED_SLUGS or Event.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug, n = f'{base}-{n}', n + 1
            self.slug = slug
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse('events:detail', args=[self.slug])

    @property
    def last_day(self):
        return max([self.end_date or self.start_date] + [m.date for m in self.meetings.all()])

    @property
    def next_meeting(self):
        """The next date from today on, or the last one."""
        by_date = sorted(self.meetings.all(), key=lambda m: (m.date, m.start_time))
        day = timezone.localdate()
        return next((m for m in by_date if m.date >= day), by_date[-1] if by_date else None)

    @property
    def has_ended(self):
        return self.last_day < timezone.localdate()

    @property
    def is_live_now(self):
        """Marked live by the director and not left behind. One spare day covers play past midnight."""
        return self.status == self.STATUS_LIVE and self.last_day >= timezone.localdate() - timedelta(days=1)

    @property
    def is_registration_open(self):
        """Open by the director's switch; closes by itself after the event's last day."""
        return not self.has_ended and self.registration_status == self.REG_OPEN and self.status in (self.STATUS_UPCOMING,
                                                                             self.STATUS_LIVE)

    @property
    def map_query(self):
        """What map apps search for: the address when there is one, otherwise the venue."""
        return self.address or self.venue

    @cached_property
    def has_multiple_divisions(self):
        return self.divisions.count() > 1

    @property
    def is_league(self):
        return self.kind == self.KIND_LEAGUE

    @property
    def uses_standings(self):
        return self.kind in self.STANDINGS_KINDS

    @property
    def ranking_locked(self):
        """Nobody may change how teams are ranked once there is a result or a bracket."""
        return bool(self.pk) and (self.play_started or self.divisions.filter(seeds_published=True).exists())

    @property
    def play_started(self):
        return Match.objects.filter(event=self, status__in=Match.DONE_STATUSES).exists()


class EventRole(models.Model):
    COADMIN, SCOREKEEPER = 'coadmin', 'scorekeeper'
    ROLE_CHOICES = [(COADMIN, 'Co-admin'), (SCOREKEEPER, 'Scorekeeper')]
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='roles')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='event_roles')
    role = models.CharField(max_length=12, choices=ROLE_CHOICES)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['event', 'user', 'role'], name='unique_event_role')]

    def __str__(self):
        return f'{display_name_for(self.user)} — {self.get_role_display()} ({self.event})'


class ClubRole(models.Model):
    """Staff of a club.

    A director manages every event the club hosts and its staff. An organizer
    creates events for the club and manages only the events they direct or are
    given a role in. Following a club or joining its events never grants either.
    """
    DIRECTOR, ORGANIZER = 'director', 'organizer'
    ROLE_CHOICES = [(DIRECTOR, 'Club director'), (ORGANIZER, 'Organizer')]
    club = models.ForeignKey(Club, on_delete=models.CASCADE, related_name='staff')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='club_roles')
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['club', 'user'], name='one_role_per_club')]

    def __str__(self):
        return f'{display_name_for(self.user)} — {self.get_role_display()} ({self.club})'


class ClubFollow(models.Model):
    """A player following a club. One of them may be their home club. No rights come with it."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='club_follows')
    club = models.ForeignKey(Club, on_delete=models.CASCADE, related_name='followers')
    is_home = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'club'], name='follow_club_once'),
            models.UniqueConstraint(fields=['user'], condition=Q(is_home=True), name='one_home_club'),
        ]

    def __str__(self):
        return f'{display_name_for(self.user)} follows {self.club}'


class DivisionQuerySet(models.QuerySet):
    def with_spots(self):
        """Count the taken spots of many divisions in one query."""
        # Counting drops the model's default order, so it is repeated here.
        return self.annotate(counted_spots=models.Count('entries', filter=Q(entries__status='active'))).order_by(
            *self.model._meta.ordering)


class Division(models.Model):
    LEVEL_CHOICES = [('beginner', 'Beginner'), ('intermediate', 'Intermediate'), ('advanced', 'Advanced')]
    CATEGORY_CHOICES = [('womens', "Women's Doubles"), ('mens', "Men's Doubles"), ('mixed', 'Mixed Doubles')]
    FIXED, SCRAMBLE = 'fixed', 'scramble'
    FORMAT_CHOICES = [(FIXED, 'Fixed doubles — partners stay together'),
                      (SCRAMBLE, 'Scramble — rotate partners, individual standings')]
    PLAYOFF_CHOICES = [(0, 'No playoff — leaderboard decides'), (2, 'Top 2 final'),
                       (4, 'Top 4 bracket'), (8, 'Top 8 bracket')]

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='divisions')
    level = models.CharField(max_length=20, choices=LEVEL_CHOICES)
    category = models.CharField(max_length=10, choices=CATEGORY_CHOICES)
    format = models.CharField(max_length=10, choices=FORMAT_CHOICES, default=FIXED)
    capacity = models.PositiveSmallIntegerField(
        help_text='Team spots for fixed doubles, player spots for a scramble.')
    playoff_size = models.PositiveSmallIntegerField(choices=PLAYOFF_CHOICES, default=0)
    eligibility_note = models.CharField(
        max_length=200, blank=True, verbose_name='Who may enter (optional)',
        help_text='For example “Women 50 and over” or “Rated 3.5 or below”. Players confirm it when they join; '
                  'for doubles, each partner with an account confirms. Leave empty for no confirmation.')
    seeds = models.JSONField(default=list, blank=True)  # entry ids in seed order once published
    seeds_published = models.BooleanField(default=False)
    seeded_from = models.JSONField(default=list, blank=True)  # standings order when seeds were published
    tie_overrides = models.JSONField(default=list, blank=True)  # director-ordered tie groups
    champion = models.ForeignKey('Entry', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    finished = models.BooleanField(default=False)

    objects = DivisionQuerySet.as_manager()

    class Meta:
        ordering = ['event', 'level', 'category']

    def __str__(self):
        return self.name

    @property
    def name(self):
        return f'{self.get_level_display()} {self.get_category_display()}'

    @property
    def is_scramble(self):
        return self.format == self.SCRAMBLE

    @property
    def unit(self):
        return 'player' if self.is_scramble else 'team'

    @property
    def per_match(self):
        return 4 if self.is_scramble else 2

    def active_entries(self):
        return self.entries.filter(status=Entry.ACTIVE)

    @property
    def spots_taken(self):
        counted = getattr(self, 'counted_spots', None)      # set by with_spots() on pages that only read
        return self.active_entries().count() if counted is None else counted

    @property
    def spots_remaining(self):
        return max(0, self.capacity - self.spots_taken)

    @property
    def spots_label(self):
        n = self.spots_remaining
        if n == 0:
            return 'Full'
        return f"{n} of {self.capacity} {self.unit} spot{'s' if self.capacity != 1 else ''} left"

    @property
    def availability(self):
        """How urgent the remaining spots are: open, limited, last or full."""
        left = self.spots_remaining
        if left <= 1:
            return 'last' if left else 'full'
        few = max(2, -(-self.capacity // 4))      # a quarter of the spots, at least two
        return 'limited' if left <= few and left < self.capacity else 'open'

    @property
    def joined_label(self):
        n = self.spots_taken
        return f"{n} {self.unit}{'s' if n != 1 else ''} joined"


class EntryQuerySet(models.QuerySet):
    def with_names(self):
        """Everything needed to show an entry's name."""
        return self.select_related('division', 'player1__player', 'player2__player')


class Entry(models.Model):
    """One capacity unit: a fixed team, or a single scramble player."""
    ACTIVE, WITHDRAWN = 'active', 'withdrawn'
    STATUS_CHOICES = [(ACTIVE, 'Active'), (WITHDRAWN, 'Withdrawn')]
    CONFIRMED, PENDING, NEEDED = 'confirmed', 'pending', 'needed'
    PARTNER_CHOICES = [(CONFIRMED, 'Confirmed'), (PENDING, 'Waiting for partner to accept'),
                       (NEEDED, 'Partner needed')]

    division = models.ForeignKey(Division, on_delete=models.CASCADE, related_name='entries')
    player1 = models.ForeignKey(User, on_delete=models.PROTECT, related_name='entries_as_p1')
    player2 = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT,
                                related_name='entries_as_p2')
    player2_name = models.CharField(max_length=80, blank=True, help_text='Partner without an account')
    partner_status = models.CharField(max_length=10, choices=PARTNER_CHOICES, default=CONFIRMED)
    team_name = models.CharField(max_length=80, blank=True)
    spot = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=ACTIVE)
    replaces = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='replaced_by')
    created_at = models.DateTimeField(auto_now_add=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    # When each person confirmed the division's eligibility note themselves. Blank when they never did:
    # entries from before the note existed, staff registrations, and partners without an account.
    player1_confirmed_at = models.DateTimeField(null=True, blank=True)
    player2_confirmed_at = models.DateTimeField(null=True, blank=True)

    objects = EntryQuerySet.as_manager()

    class Meta:
        ordering = ['division', 'spot']
        verbose_name_plural = 'entries'
        constraints = [
            # The database itself refuses a second active claim on a spot,
            # so the last spot can never be overbooked.
            models.UniqueConstraint(fields=['division', 'spot'], condition=Q(status='active'),
                                    name='one_active_entry_per_spot'),
            models.UniqueConstraint(fields=['division', 'player1'], condition=Q(status='active'),
                                    name='one_active_entry_per_player'),
        ]

    def __str__(self):
        return self.name

    @property
    def partner_display(self):
        """The real partner name: for staff and the player who registered."""
        if self.player2_id:
            return display_name_for(self.player2)
        return self.player2_name

    @property
    def partner_public(self):
        """What everyone else sees: nobody is named before they accept."""
        if self.partner_status == self.PENDING:
            return 'partner pending'
        if self.partner_status == self.NEEDED:
            return 'partner needed'
        return self.partner_display or 'TBD'

    @property
    def name(self):
        if self.team_name and '@' not in self.team_name:      # never show an email saved before the check
            return self.team_name
        if self.division.is_scramble:
            return display_name_for(self.player1)
        return f'{display_name_for(self.player1)} & {self.partner_public}'

    @property
    def is_active(self):
        return self.status == self.ACTIVE

    def people(self):
        """(user_or_None, name) for each person in this entry."""
        out = [(self.player1, display_name_for(self.player1))]
        if not self.division.is_scramble:
            confirmed = self.partner_status == self.CONFIRMED
            out.append((self.player2 if confirmed else None, self.partner_public))
        return out


class Meeting(models.Model):
    """One league week or tournament day, configured independently."""
    DRAFT, PUBLISHED, COMPLETED = 'draft', 'published', 'completed'
    STATUS_CHOICES = [(DRAFT, 'Draft — only staff can see it'), (PUBLISHED, 'Published'),
                      (COMPLETED, 'Completed')]

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='meetings')
    number = models.PositiveSmallIntegerField()
    label = models.CharField(max_length=60, blank=True)
    date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    courts = models.PositiveSmallIntegerField(default=4)
    slot_minutes = models.PositiveSmallIntegerField(
        default=20, help_text='Length of one match slot, including changeover.')
    rest_minutes = models.PositiveSmallIntegerField(
        default=0, help_text='Minimum rest between matches for the same team or player.')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=DRAFT)
    report = models.JSONField(default=dict, blank=True)  # last generation report
    proposal = models.JSONField(null=True, blank=True)   # unpublished changes to a published meeting
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['event', 'number']
        constraints = [models.UniqueConstraint(fields=['event', 'number'], name='unique_meeting_number')]

    def __str__(self):
        return f'{self.event} — {self.title}'

    @property
    def title(self):
        if self.label:
            return self.label
        return f'Week {self.number}' if self.event.is_league else f'Session {self.number}'

    @property
    def window_minutes(self):
        start = datetime.combine(self.date, self.start_time)
        end = datetime.combine(self.date, self.end_time)
        return max(0, int((end - start).total_seconds() // 60))

    @property
    def slot_count(self):
        return self.window_minutes // self.slot_minutes if self.slot_minutes else 0

    def slot_time(self, slot):
        return (datetime.combine(self.date, self.start_time) + timedelta(minutes=slot * self.slot_minutes)).time()

    def slot_times(self):
        return [self.slot_time(s) for s in range(self.slot_count)]

    @property
    def is_published(self):
        return self.status in (self.PUBLISHED, self.COMPLETED)


class MeetingPlan(models.Model):
    """Per-division targets and rules for one meeting."""
    RULE_CHOICES = [
        ('count', 'A number of matches against available opponents'),
        ('rr1', 'Every opponent once (round robin)'),
        ('rr2', 'Every opponent twice (double round robin)'),
        ('rotation', 'Scramble: every player partners every other player once'),
    ]
    REMATCH_CHOICES = [
        ('avoid_meeting', 'Avoid rematches within this meeting'),
        ('avoid_league', 'Avoid rematches across the whole league (prefer new opponents)'),
        ('allow', 'Allow rematches'),
    ]
    CHOICE_CHOICES = [('', '—'), ('down', 'Round down'), ('up', 'Round up'), ('accept', 'Accept uneven'),
                      ('use_per', 'Use matches per participant'), ('use_total', 'Use total matches')]

    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name='plans')
    division = models.ForeignKey(Division, on_delete=models.CASCADE, related_name='plans')
    rule = models.CharField(max_length=10, choices=RULE_CHOICES, default='count')
    matches_per_entry = models.PositiveSmallIntegerField(null=True, blank=True)
    total_matches = models.PositiveSmallIntegerField(null=True, blank=True)
    target_choice = models.CharField(max_length=10, choices=CHOICE_CHOICES, blank=True)
    choice_basis = models.CharField(max_length=60, blank=True)      # the numbers target_choice was made for
    rematch_policy = models.CharField(max_length=15, choices=REMATCH_CHOICES, default='avoid_meeting')
    absent = models.ManyToManyField(Entry, blank=True, related_name='absent_from')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['meeting', 'division'], name='unique_plan')]

    def __str__(self):
        return f'{self.meeting.title} — {self.division}'

    def roster(self):
        absent = set(self.absent.values_list('id', flat=True))
        return [e for e in self.division.active_entries().with_names()
                if e.id not in absent]


class RequestedPairing(models.Model):
    plan = models.ForeignKey(MeetingPlan, on_delete=models.CASCADE, related_name='requested')
    entry_a = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name='+')
    entry_b = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name='+')

    def __str__(self):
        return f'{self.entry_a} vs {self.entry_b}'


class MatchQuerySet(models.QuerySet):
    def with_names(self):
        """Everything needed to show matches: one query per side instead of several per match."""
        sides = [models.Prefetch(s, queryset=Entry.objects.with_names()) for s in ('a1', 'a2', 'b1', 'b2')]
        return self.select_related('division', 'meeting', 'event').prefetch_related(*sides, 'lineup')


class Match(models.Model):
    POOL, PLAYOFF = 'pool', 'playoff'
    STAGE_CHOICES = [(POOL, 'Round robin / league'), (PLAYOFF, 'Playoff')]
    SCHEDULED, COMPLETED, FORFEIT, CANCELLED = 'scheduled', 'completed', 'forfeit', 'cancelled'
    STATUS_CHOICES = [(SCHEDULED, 'Scheduled'), (COMPLETED, 'Completed'), (FORFEIT, 'Forfeit'),
                      (CANCELLED, 'Cancelled')]
    DONE_STATUSES = (COMPLETED, FORFEIT)

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='matches')
    division = models.ForeignKey(Division, on_delete=models.CASCADE, related_name='matches')
    meeting = models.ForeignKey(Meeting, null=True, blank=True, on_delete=models.CASCADE, related_name='matches')
    stage = models.CharField(max_length=10, choices=STAGE_CHOICES, default=POOL)
    playoff_round = models.PositiveSmallIntegerField(null=True, blank=True)
    bracket_position = models.PositiveSmallIntegerField(null=True, blank=True)
    slot_index = models.PositiveSmallIntegerField(null=True, blank=True)
    court = models.PositiveSmallIntegerField(null=True, blank=True)
    start_time = models.TimeField(null=True, blank=True)
    a1 = models.ForeignKey(Entry, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    a2 = models.ForeignKey(Entry, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    b1 = models.ForeignKey(Entry, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    b2 = models.ForeignKey(Entry, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    score_a = models.PositiveSmallIntegerField(null=True, blank=True)
    score_b = models.PositiveSmallIntegerField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=SCHEDULED)
    forfeit_winner = models.CharField(max_length=1, blank=True, choices=[('A', 'Side A'), ('B', 'Side B')])
    was_rescheduled = models.BooleanField(default=False)
    reschedule_note = models.CharField(max_length=160, blank=True)
    cancel_note = models.CharField(max_length=120, blank=True)
    disputed = models.BooleanField(default=False)
    dispute_note = models.CharField(max_length=240, blank=True)
    score_entered_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    score_entered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = MatchQuerySet.as_manager()

    class Meta:
        ordering = ['meeting__number', 'slot_index', 'court', 'id']
        verbose_name_plural = 'matches'

    def __str__(self):
        return f'{self.side_label("A")} vs {self.side_label("B")}'

    def side_entries(self, side):
        pair = (self.a1, self.a2) if side == 'A' else (self.b1, self.b2)
        return [e for e in pair if e is not None]

    def side_entry_ids(self, side):
        pair = (self.a1_id, self.a2_id) if side == 'A' else (self.b1_id, self.b2_id)
        return tuple(e for e in pair if e is not None)

    def entry_ids(self):
        return self.side_entry_ids('A') + self.side_entry_ids('B')

    def side_label(self, side):
        entries = self.side_entries(side)
        if not entries:
            return 'TBD'
        return ' & '.join(e.name for e in entries)

    def lineup_names(self, side):
        return [l.name for l in self.lineup.all() if l.side == side]

    @property
    def label_a(self):
        return self.side_label('A')

    @property
    def label_b(self):
        return self.side_label('B')

    @property
    def players_a(self):
        return ' & '.join(self.lineup_names('A'))

    @property
    def players_b(self):
        return ' & '.join(self.lineup_names('B'))

    @property
    def is_done(self):
        return self.status in self.DONE_STATUSES

    @property
    def is_placed(self):
        return self.slot_index is not None and self.court is not None

    @property
    def winner_side(self):
        if self.status == self.FORFEIT:
            return self.forfeit_winner or None
        if self.status == self.COMPLETED and self.score_a is not None and self.score_b is not None:
            if self.score_a != self.score_b:
                return 'A' if self.score_a > self.score_b else 'B'
        return None

    def has_user(self, user):
        if not user.is_authenticated:
            return False
        return any(l.user_id == user.pk for l in self.lineup.all())

    def user_side(self, user):
        for l in self.lineup.all():
            if l.user_id == user.pk:
                return l.side
        return None


class MatchLineup(models.Model):
    """Snapshot of who played. Frozen once a match is done so substitutions
    never rewrite who earned a completed result."""
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name='lineup')
    side = models.CharField(max_length=1)
    entry = models.ForeignKey(Entry, on_delete=models.PROTECT, related_name='+')
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='lineups')
    name = models.CharField(max_length=80)

    class Meta:
        ordering = ['side', 'id']


class ScoreAudit(models.Model):
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name='audits')
    user = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name='+')
    action = models.CharField(max_length=40)
    old_value = models.CharField(max_length=60, blank=True)
    new_value = models.CharField(max_length=60, blank=True)
    note = models.CharField(max_length=240, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-at']


class Alert(models.Model):
    """A change to someone's match, shown under Updates. Made by services/alerts.py."""
    ICONS = {'moved': 'switch', 'cancelled': 'close', 'removed': 'close', 'lineup': 'user',
             'new': 'calendar', 'published': 'calendar', 'hidden': 'calendar', 'organizer': 'organize'}

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='alerts')
    event = models.ForeignKey(Event, null=True, blank=True, on_delete=models.CASCADE, related_name='+')
    match = models.ForeignKey(Match, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    kind = models.CharField(max_length=12)
    text = models.CharField(max_length=300)
    created_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['user', 'read_at'], name='alert_unread')]

    def __str__(self):
        return self.text

    @property
    def icon(self):
        return self.ICONS.get(self.kind, 'calendar')
