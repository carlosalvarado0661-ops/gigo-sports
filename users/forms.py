from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm

from .models import Player


class EmailLoginForm(AuthenticationForm):
    username = forms.EmailField(
        label='Email', widget=forms.EmailInput(attrs={'autofocus': True, 'autocomplete': 'email'}))
    error_messages = {
        'invalid_login': 'That email and password do not match. Please try again.',
        'inactive': 'This account is inactive.',
    }


class SignupForm(UserCreationForm):
    email = forms.EmailField(widget=forms.EmailInput(attrs={'autocomplete': 'email'}))
    display_name = forms.CharField(label='Name shown on schedules', max_length=80)
    skill_level = forms.ChoiceField(choices=Player.LEVEL_CHOICES, initial='intermediate')

    class Meta:
        model = get_user_model()
        fields = ('email',)

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if get_user_model().objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('An account with this email already exists. Try logging in.')
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data['email']
        user.username = self.cleaned_data['email']
        name = self.cleaned_data['display_name'].strip()
        user.first_name = name.split(' ')[0][:150]
        if commit:
            user.save()
            Player.objects.create(user=user, display_name=name,
                                  skill_level=self.cleaned_data['skill_level'])
        return user


class ProfileForm(forms.ModelForm):
    class Meta:
        model = Player
        fields = ['display_name', 'skill_level', 'gender', 'phone']
        labels = {'display_name': 'Name shown on schedules', 'phone': 'Mobile (optional)'}
