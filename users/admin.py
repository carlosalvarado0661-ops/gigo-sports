from django.contrib import admin

from .models import Player


@admin.register(Player)
class PlayerAdmin(admin.ModelAdmin):
    list_display = ('display_name', 'user', 'skill_level', 'is_organizer')
    list_filter = ('skill_level', 'is_organizer')
    exclude = ('photo',)      # photos are only changed through the checked Edit profile form
    search_fields = ('display_name', 'user__email')
