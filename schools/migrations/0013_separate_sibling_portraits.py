import re
import unicodedata
from django.core.exceptions import ValidationError
from django.db import migrations, models


def normalized(value):
    return ''.join(char for char in unicodedata.normalize('NFKD', value.casefold()) if not unicodedata.combining(char)).strip()


def split_explicit_merges(apps, schema_editor):
    Child = apps.get_model('schools', 'Child')
    Profile = apps.get_model('schools', 'ChildProfile')
    for child in Child.objects.using(schema_editor.connection.alias).filter(with_sibling=True).exclude(merged_child_ids=[]).iterator():
        parts = re.split(r'\s*[&+]\s*', child.first_name)
        if len(child.merged_child_ids) != 1 or len(parts) != 2 or not all(parts):
            continue
        try:
            profile = Profile.objects.using(schema_editor.connection.alias).filter(pk=child.merged_child_ids[0]).first()
        except (ValueError, TypeError, ValidationError):
            continue
        if profile and normalized(parts[1]) == normalized(profile.first_name):
            Child.objects.using(schema_editor.connection.alias).filter(pk=child.pk).update(first_name=parts[0], sibling_first_name=parts[1])


def combine_names(apps, schema_editor):
    Child = apps.get_model('schools', 'Child')
    for child in Child.objects.using(schema_editor.connection.alias).filter(with_sibling=True).exclude(sibling_first_name='').iterator():
        Child.objects.using(schema_editor.connection.alias).filter(pk=child.pk).update(first_name=f'{child.first_name} & {child.sibling_first_name}', sibling_first_name='')


class Migration(migrations.Migration):
    dependencies = [('schools', '0012_sibling_recognition')]
    operations = [
        migrations.AddField(model_name='child', name='sibling_first_name', field=models.CharField('Prenume frate/soră', max_length=120, blank=True, help_text='Prenumele celuilalt copil din același pachet și album. Fiecare copil poate avea propriul portret.')),
        migrations.AddField(model_name='assistantuploadreceipt', name='reference_person', field=models.CharField(max_length=7, default='primary', choices=[('primary', 'Copil'), ('sibling', 'Frate/soră')])),
        migrations.RunPython(split_explicit_merges, combine_names),
    ]
