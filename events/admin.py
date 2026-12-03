"""Django Admin is a fallback for superusers; directors use /organize/."""
from django.contrib import admin

from .models import (City, Club, ClubFollow, ClubRole, Division, Entry, Event, EventRole, Match, MatchLineup, Meeting,
                     MeetingPlan, ScoreAudit, Sport)


@admin.register(Sport)
class SportAdmin(admin.ModelAdmin):
    list_display = ('name', 'order', 'is_active')
    prepopulated_fields = {'slug': ('name',)}


@admin.register(City)
class CityAdmin(admin.ModelAdmin):
    list_display = ('name', 'state', 'slug', 'latitude', 'longitude', 'is_active')
    prepopulated_fields = {'slug': ('name', 'state')}


class ClubRoleInline(admin.TabularInline):
    model = ClubRole
    extra = 0
    autocomplete_fields = ('user',)


@admin.register(Club)
class ClubAdmin(admin.ModelAdmin):
    list_display = ('name', 'city', 'is_active')
    list_filter = ('city', 'is_active')
    search_fields = ('name',)
    prepopulated_fields = {'slug': ('name',)}
    inlines = [ClubRoleInline]


admin.site.register(ClubFollow)


class DivisionInline(admin.TabularInline):
    model = Division
    extra = 0
    fields = ('level', 'category', 'format', 'capacity', 'playoff_size', 'eligibility_note')


class RoleInline(admin.TabularInline):
    model = EventRole
    extra = 0


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ('name', 'kind', 'start_date', 'host_club', 'city', 'status', 'registration_status', 'visibility', 'director')
    list_filter = ('host_club', 'city', 'kind', 'status', 'registration_status', 'visibility')
    search_fields = ('name', 'venue', 'join_code')
    inlines = [DivisionInline, RoleInline]

    def get_readonly_fields(self, request, obj=None):
        return ('ranking_basis', 'tiebreakers', 'forfeit_points') if obj and obj.ranking_locked else ()


@admin.register(Entry)
class EntryAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'division', 'spot', 'status')
    list_filter = ('status', 'division__event')


class LineupInline(admin.TabularInline):
    model = MatchLineup
    extra = 0


@admin.register(Match)
class MatchAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'event', 'meeting', 'stage', 'slot_index', 'court', 'status', 'score_a', 'score_b')
    list_filter = ('event', 'stage', 'status')
    inlines = [LineupInline]


admin.site.register(Meeting)
admin.site.register(MeetingPlan)
admin.site.register(ScoreAudit)
admin.site.site_header = 'GIGO Sports — admin fallback'
