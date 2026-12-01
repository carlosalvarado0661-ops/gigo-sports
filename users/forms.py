from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.db import transaction
from django.db.models import Q

from .models import Player, delete_photo_file, fallback_name
from .photos import clean_photo

NAME_MAX = 39      # two names and a space fit the 80-character public name


class EmailLoginForm(AuthenticationForm):
    username = forms.EmailField(
        label='Email', widget=forms.EmailInput(attrs={'autofocus': True, 'autocomplete': 'email'}))
    error_messages = {
        'invalid_login': 'That email and password do not match. Please try again.',
        'inactive': 'This account is inactive.',
        'blocked': 'Too many tries. Wait 15 minutes, or reset your password.',
    }

    def get_invalid_login_error(self):
        if getattr(self.request, 'login_blocked', False):
            return forms.ValidationError(self.error_messages['blocked'], code='blocked')
        return super().get_invalid_login_error()


class NameFieldsMixin:
    """First and last name are public on schedules, so they may not be an email."""

    def _clean_name(self, field):
        value = ' '.join(self.cleaned_data[field].split())
        if '@' in value:
            raise forms.ValidationError('Use a name, not an email address. Names are shown publicly.')
        return value

    def clean_first_name(self):
        return self._clean_name('first_name')

    def clean_last_name(self):
        return self._clean_name('last_name')


class SignupForm(NameFieldsMixin, UserCreationForm):
    first_name = forms.CharField(max_length=NAME_MAX, widget=forms.TextInput(attrs={'autocomplete': 'given-name'}))
    last_name = forms.CharField(max_length=NAME_MAX, widget=forms.TextInput(attrs={'autocomplete': 'family-name'}))
    email = forms.EmailField(max_length=150, widget=forms.EmailInput(attrs={'autocomplete': 'email'}),
                             help_text='Private. Used to log in.')
    field_order = ['first_name', 'last_name', 'email', 'password1', 'password2']

    class Meta:
        model = get_user_model()
        fields = ('first_name', 'last_name', 'email')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['password1'].help_text = 'At least 8 characters, not a common password.'
        self.fields['password2'].label = 'Confirm password'
        self.fields['password2'].help_text = ''

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if get_user_model().objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exists():
            raise forms.ValidationError('An account with this email already exists. Try logging in.')
        return email

    @transaction.atomic
    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = user.username = self.cleaned_data['email']
        if commit:
            user.save()
            Player.objects.create(user=user, display_name=user.get_full_name())
        return user


class ProfileForm(NameFieldsMixin, forms.ModelForm):
    first_name = forms.CharField(max_length=NAME_MAX, widget=forms.TextInput(attrs={'autocomplete': 'given-name'}))
    last_name = forms.CharField(max_length=NAME_MAX, widget=forms.TextInput(attrs={'autocomplete': 'family-name'}))
    new_photo = forms.FileField(
        label='Profile photo', required=False, help_text='JPEG, PNG or WebP, up to 5 MB.',
        widget=forms.FileInput(attrs={'accept': 'image/jpeg,image/png,image/webp'}))
    remove_photo = forms.BooleanField(label='Remove photo', required=False)
    field_order = ['first_name', 'last_name', 'country', 'skill_level', 'about', 'phone', 'gender']

    class Meta:
        model = Player
        fields = ['country', 'skill_level', 'about', 'phone', 'gender']
        labels = {'country': 'Country / nationality', 'skill_level': 'Pickleball skill level', 'about': 'About me',
                  'phone': 'Mobile'}
        widgets = {'about': forms.Textarea(attrs={'rows': 4, 'maxlength': 300}),
                   'phone': forms.TextInput(attrs={'type': 'tel', 'autocomplete': 'tel'})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        user = self.instance.user
        first, last = user.first_name, user.last_name
        if not (first and last) and self.instance.display_name != f'Player {user.pk}':
            first, _, last = self.instance.display_name.partition(' ')   # accounts from before last names
        self.fields['first_name'].initial, self.fields['last_name'].initial = first, last
        self.fields['country'].choices = [('', 'Not set')] + [c for c in self.fields['country'].choices if c[0]]

    def clean_new_photo(self):
        upload = self.cleaned_data.get('new_photo')
        return clean_photo(upload) if upload else None

    @transaction.atomic
    def save(self, commit=True):
        from events.services.lineups import rename_player
        player = super().save(commit=False)
        user = player.user
        user.first_name, user.last_name = self.cleaned_data['first_name'], self.cleaned_data['last_name']
        user.save(update_fields=['first_name', 'last_name'])
        player.display_name = user.get_full_name() or fallback_name(user)
        storage, old = player.photo.storage, player.photo.name
        if self.cleaned_data['new_photo']:
            player.photo = self.cleaned_data['new_photo']
        elif self.cleaned_data['remove_photo']:
            player.photo = ''
        player.save()
        if old and old != player.photo.name:
            delete_photo_file(storage, old)
        rename_player(user, player.display_name)
        return player
