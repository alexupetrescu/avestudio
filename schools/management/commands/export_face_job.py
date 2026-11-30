from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from schools.models import SchoolClass
from schools.workflow_export import build_export


class Command(BaseCommand):
    help = 'Explicitly export selected classes for the local workflow; no face processing or database writes.'

    def add_arguments(self, parser):
        parser.add_argument('--class', dest='classes', action='append', required=True)
        parser.add_argument('--output', type=Path, required=True)

    def handle(self, *args, **options):
        target = options['output']
        if target.exists():
            raise CommandError('The output already exists. Choose a new filename.')
        classes = SchoolClass.objects.filter(pk__in=options['classes'])
        if classes.count() != len(set(options['classes'])):
            raise CommandError('One or more classes were not found.')
        with build_export(classes) as source, target.open('xb') as output:
            for block in iter(lambda: source.read(1024 * 1024), b''):
                output.write(block)
        self.stdout.write(self.style.SUCCESS(f'Export written to {target}'))
