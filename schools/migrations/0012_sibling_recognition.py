from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('schools', '0011_local_workflow_deliveries')]
    operations = [
        migrations.AddField(model_name='child', name='with_sibling', field=models.BooleanField(default=False, verbose_name='Cu frate/soră', help_text='Un singur pachet pentru frați: toate fotografiile în albumul comun; calendarul preferă o fotografie cu ambii copii.')),
        migrations.AddField(model_name='child', name='merged_child_ids', field=models.JSONField(default=list, blank=True, editable=False)),
        migrations.AddField(model_name='facereference', name='embedding_model', field=models.CharField(max_length=180, blank=True, default='', editable=False)),
        migrations.AddField(model_name='facereference', name='additional_embeddings', field=models.JSONField(default=list, blank=True, editable=False)),
        migrations.AddField(model_name='facereference', name='person_key', field=models.CharField(max_length=80, blank=True, default='', editable=False)),
    ]
