import csv
import json
import re
import uuid

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Prefetch, prefetch_related_objects
from django.core.paginator import Paginator
from django.http import HttpResponse, JsonResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html, format_html_join
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.views.decorators.csrf import csrf_protect

from . import face_engine, pricing
from .offers import catalog_for_class, child_package_quantities
from .face_tasks import add_match, start_face_job
from .forms import ChildReferencePhotoForm, ExistingChildForm, NewSessionRosterForm, ChildPackageForm, ChildPackageInlineFormSet, SessionPackageFormSet
from .forms import FaceReferenceForm, FaceReferenceInlineFormSet
from .siblings import latest_reference, reference_key
from .sessions import album_enrollments, copy_roster
from .uploads import ClassUploadAdminMixin
from .pdf import class_list_filename, render_class_list_pdf
from .workflow_export import can_export as can_export_workflow, export_response as workflow_export_response
from . import workflow_delivery
from . import workflow_admin  # Registers the separate, unpublished delivery queue.
from .models import (
    Child, ChildProfile, ClassAssistant, ClassPhoto, FaceJob, FaceReference, PhotoMatch, PhotoSession, School, SchoolClass, PhotoPackage, PackageItem, SessionPackage, WorkflowDelivery, fold_name,
)

LOW_CONFIDENCE = 0.35


@admin.register(ClassAssistant)
class ClassAssistantAdmin(admin.ModelAdmin):
    list_display = ('user', 'school_class')
    list_select_related = ('user', 'school_class__school', 'school_class__session')
    search_fields = ('user__username', 'school_class__name', 'school_class__school__name')
    autocomplete_fields = ('user', 'school_class')

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    has_add_permission = has_view_permission
    has_change_permission = has_view_permission
    has_delete_permission = has_view_permission


def _is_image(uploaded_file):
    content_type = getattr(uploaded_file, 'content_type', '') or ''
    return content_type.startswith('image/')


def _upload_response(request, url):
    """AJAX uploads (progress bar) get the target URL as JSON so Django messages survive."""
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'redirect': url})
    return redirect(url)


def _names_from_filename(filename: str) -> tuple[str, str]:
    """'Popescu-Ana-Maria.jpg' -> ('Popescu', 'Ana-Maria'); 'ana popescu' -> ('ana', 'popescu').
    Convention: surname first, then given names."""
    stem = re.sub(r'\.[^.]+$', '', filename)
    stem = re.sub(r'\s*\([^)]*\)\s*$', '', stem)
    tokens = [t for t in re.split(r'[\s_]+|-(?=[A-Za-zÀ-ž])', stem) if t]
    if not tokens:
        return ('', stem)
    if len(tokens) == 1:
        return (tokens[0].title(), '')
    return (tokens[0].title(), ' '.join(t.title() for t in tokens[1:]))


def _child_from_reference_name(school_class: SchoolClass, filename: str, children_by_key: dict) -> Child:
    key = fold_name(filename)
    if key in children_by_key:
        return children_by_key[key]
    last, first = _names_from_filename(filename)
    child = Child.objects.create(school_class=school_class, last_name=last, first_name=first or '-')
    children_by_key[child.match_key] = child
    return child


# ---------------------------------------------------------------------------
# Inlines
# ---------------------------------------------------------------------------

class SchoolClassInline(admin.TabularInline):
    model = SchoolClass
    extra = 0
    fields = ('name', 'session', 'teacher_name', 'teacher_phone', 'shoot_date', 'shoot_time', 'pin', 'links')
    readonly_fields = ('pin', 'links')
    show_change_link = True

    def links(self, obj):
        if not obj.pk:
            return '-'
        return format_html(
            '<a href="{}">Upload</a> · <a href="{}">Faces</a> · <a href="{}" target="_blank">Cards</a>',
            reverse('admin:schools_schoolclass_upload', args=[obj.pk]),
            reverse('admin:schools_schoolclass_faces', args=[obj.pk]),
            reverse('admin:schools_schoolclass_print_cards', args=[obj.pk]),
        )
    links.short_description = 'Tools'


class ChildInline(admin.TabularInline):
    model = Child
    form = ChildPackageForm
    formset = ChildPackageInlineFormSet
    extra = 0
    ordering = ('entry_index',)
    template = 'admin/schools/child/inline.html'

    class Media:
        js = ('admin/js/child_roster.js?v=20261204-siblings',)
        css = {'all': ('admin/css/child_sort.css',)}
    fields = ('last_name', 'first_name', 'with_sibling', 'sibling_first_name', 'package_a', 'package_b', 'package_c', 'package_d', 'package_e',
              'entry_index', 'added_at', 'pin', 'reference_photo', 'photo_count', 'album_link')
    readonly_fields = ('entry_index', 'added_at', 'pin', 'reference_photo', 'photo_count', 'album_link')
    show_change_link = True

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _photo_count=Count('photos', distinct=True),
        ).prefetch_related('face_references', 'childpackagechoice_set', 'school_class__session__package_offers__package__items')

    def get_fields(self, request, obj=None):
        fields = list(super().get_fields(request, obj))
        fields = [field for field in fields if field not in [f'package_{key}' for key in pricing.LETTERS]]
        fields.insert(2, 'package_selection')
        if not (self.has_change_permission(request, obj)
                and request.user.has_perm('schools.add_facereference')):
            return [field for field in fields if field != 'reference_photo']
        return fields

    @admin.display(description='Added at')
    def added_at(self, obj):
        return timezone.localtime(obj.created_at).strftime('%d.%m.%Y %H:%M:%S') if obj.created_at else '-'

    def reference_photo(self, obj):
        if not obj or obj._state.adding:
            return 'Save the child first.'
        references = list(obj.face_references.all())
        if not references and obj.profile_id:
            previous = FaceReference.objects.filter(child__profile_id=obj.profile_id).last()
            references = [previous] if previous else []
        people = [('primary', obj.first_name)]
        if obj.with_sibling and obj.sibling_first_name:
            people.append(('sibling', obj.sibling_first_name))
        return format_html_join('', '<div>{}<a href="{}">{} · Upload / Camera</a></div>', (
            (format_html('<img src="{}" class="ave-thumb ave-thumb-sm" alt="{}" loading="lazy"> ', portrait.image.url, name) if (portrait := latest_reference(obj, person, references)) else '',
             reverse('admin:schools_child_upload_reference', args=[obj.pk]) + '?person=' + person, name)
            for person, name in people
        ))
    reference_photo.short_description = 'Reference photo'

    def photo_count(self, obj):
        return getattr(obj, '_photo_count', 0) if obj.pk else '-'
    photo_count.short_description = 'Photos'

    def album_link(self, obj):
        if not obj.pk:
            return '-'
        return format_html('<a href="{}" target="_blank" rel="noopener">Album</a>', obj.album_url)
    album_link.short_description = 'Album'


class FaceReferenceInline(admin.TabularInline):
    model = FaceReference
    form = FaceReferenceForm
    formset = FaceReferenceInlineFormSet
    extra = 0
    fields = ('person', 'preview', 'image', 'has_embedding', 'created_at')
    readonly_fields = ('preview', 'has_embedding', 'created_at')

    def preview(self, obj):
        if obj.pk and obj.image:
            return format_html('<img src="{}" class="ave-thumb" loading="lazy" alt="" />', obj.image.url)
        return '-'

    def has_embedding(self, obj):
        from photo_workflow.opencv_engine import MODEL
        return bool(obj.embedding and obj.embedding_model.startswith(MODEL + ':'))
    has_embedding.boolean = True
    has_embedding.short_description = 'Embedded'


class PhotoMatchInline(admin.TabularInline):
    model = PhotoMatch
    extra = 0
    fields = ('child', 'source', 'confidence')
    autocomplete_fields = ('child',)


# ---------------------------------------------------------------------------
# School
# ---------------------------------------------------------------------------

@admin.register(School)
class SchoolAdmin(admin.ModelAdmin):
    list_display = ('name', 'city', 'tier', 'season', 'class_count', 'child_count', 'orders_a', 'created_at')
    list_filter = ('season', 'is_returning_customer')
    search_fields = ('name', 'city', 'contact_name')
    inlines = [SchoolClassInline]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _classes=Count('classes', distinct=True),
            _children=Count('classes__children', distinct=True),
        ).prefetch_related('classes__session__package_offers__package__items', 'classes__children__childpackagechoice_set')

    def tier(self, obj):
        return 'Returning-school prices' if obj.is_returning_customer else 'New-school prices'
    tier.short_description = 'Price tier'

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if 'is_returning_customer' in form.base_fields:
            form.base_fields['is_returning_customer'].help_text = 'Uses returning-school prices from the packages assigned to each photo session.'
        return form

    def class_count(self, obj):
        return obj._classes
    class_count.short_description = 'Classes'

    def child_count(self, obj):
        return obj._children
    child_count.short_description = 'Children'

    def orders_a(self, obj):
        counts = {'base': 0, 'extra': 0}
        for group in obj.classes.all():
            offers = catalog_for_class(group)
            for child in group.children.all():
                quantities = child_package_quantities(child)
                for offer in offers:
                    counts[offer['kind']] += quantities.get(offer['id'], 0)
        bases, extras = counts['base'], counts['extra']
        return f'Base {bases} · Extras {extras}'
    orders_a.short_description = 'Orders'


# ---------------------------------------------------------------------------
# Class
# ---------------------------------------------------------------------------

@admin.register(SchoolClass)
class SchoolClassAdmin(ClassUploadAdminMixin, admin.ModelAdmin):
    actions = ['export_workflow_action']
    list_display = ('name', 'school', 'session', 'teacher_name', 'shoot_display', 'pin_display', 'child_count', 'photo_count', 'orders_summary', 'tools')
    list_filter = ('session__year', 'session', 'school', 'shoot_date')
    search_fields = ('name', 'teacher_name', 'school__name', 'pin')
    list_select_related = ('school', 'session')
    readonly_fields = ('pin', 'qr_code', 'access_panel', 'created_at')
    inlines = [ChildInline]
    fieldsets = (
        ('Class', {'fields': ('school', 'name', 'session', 'teacher_name', 'teacher_phone')}),
        ('Photo session', {'fields': (('shoot_date', 'shoot_time'),),
                           'description': 'Shown to the teacher on the order page and on the printed class card.'}),
        ('Teacher access', {'fields': ('access_panel', 'pin', 'qr_code'),
                            'description': 'Share the link + PIN with the teacher. They fill in the children and the packages.'}),
    )
    change_form_template = 'admin/schools/schoolclass/change_form.html'
    change_list_template = 'admin/schools/schoolclass/change_list.html'

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if obj is None:
            return fieldsets
        return [(title, {**options, 'classes': (*options.get('classes', ()), 'collapse')})
                for title, options in fieldsets]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('school', 'session').prefetch_related('session__package_offers__package__items', 'children__childpackagechoice_set').annotate(
            _children=Count('children', distinct=True),
            _photos=Count('photos', distinct=True),
        )

    # --- list columns -----------------------------------------------------
    def pin_display(self, obj):
        return format_html('<span class="ave-pin">{}</span>', obj.pin)
    pin_display.short_description = 'PIN'

    def shoot_display(self, obj):
        return obj.shoot_display or mark_safe('<span class="ave-muted">not set</span>')
    shoot_display.short_description = 'Shoot'
    shoot_display.admin_order_field = 'shoot_date'

    def child_count(self, obj):
        return obj._children
    child_count.short_description = 'Children'

    def photo_count(self, obj):
        return obj._photos
    photo_count.short_description = 'Photos'

    def orders_summary(self, obj):
        quantities = [child_package_quantities(child) for child in obj.children.all()]
        return ' · '.join(f"{offer['code']} {sum(row.get(offer['id'], 0) for row in quantities)}" for offer in catalog_for_class(obj))
    orders_summary.short_description = 'Orders'

    def tools(self, obj):
        return format_html(
            '<a href="{}">Upload</a> · <a href="{}">Faces</a> · <a href="{}" target="_blank">Cards</a> · '
            '<a href="{}" target="_blank">PDF</a> · <a href="{}">CSV</a>',
            reverse('admin:schools_schoolclass_upload', args=[obj.pk]),
            reverse('admin:schools_schoolclass_faces', args=[obj.pk]),
            reverse('admin:schools_schoolclass_print_cards', args=[obj.pk]),
            reverse('admin:schools_schoolclass_list_pdf', args=[obj.pk]),
            reverse('admin:schools_schoolclass_export', args=[obj.pk]),
        )
    tools.short_description = 'Tools'

    def access_panel(self, obj):
        if not obj or not obj.pk:
            return mark_safe('<span class="ave-muted">Save the class first to get the teacher link.</span>')
        return format_html(
            '<div class="ave-access-panel">'
            '<div class="ave-access-row"><span class="ave-access-label">Teacher URL</span>'
            '<a href="{0}" target="_blank" rel="noopener">{0}</a></div>'
            '<div class="ave-access-row"><span class="ave-access-label">PIN</span><span class="ave-pin">{1}</span></div>'
            '<div class="ave-access-row"><span class="ave-access-label">Prices</span><span>{2} ({3})</span></div>'
            '{4}'
            '</div>',
            obj.teacher_url, obj.pin, ' · '.join(f"{offer['code']} {offer['price']} lei" for offer in catalog_for_class(obj)),
            'returning customer' if obj.school.is_returning_customer else 'new customer',
            format_html('<img src="{}" class="ave-qr" alt="QR" />', obj.qr_code.url) if obj.qr_code else '',
        )
    access_panel.short_description = 'Teacher access'

    # --- urls -------------------------------------------------------------
    def get_urls(self):
        urls = super().get_urls()
        wrap = self.admin_site.admin_view
        custom = [
            path('<uuid:class_id>/workflow-export.zip', wrap(self.export_workflow), name='schools_schoolclass_workflow_export'),
            path('<uuid:class_id>/new-session/', wrap(self.new_session), name='schools_schoolclass_new_session'),
            path('<uuid:class_id>/existing-child/', wrap(self.existing_child), name='schools_schoolclass_existing_child'),
            path('bulk-upload/', wrap(self.bulk_upload), name='schools_schoolclass_bulk_upload'),
            path('<uuid:class_id>/upload/', wrap(self.bulk_upload), name='schools_schoolclass_upload'),
            path('<uuid:class_id>/faces/', wrap(self.faces_page), name='schools_schoolclass_faces'),
            path('<uuid:class_id>/faces/status.json', wrap(self.faces_status), name='schools_schoolclass_faces_status'),
            path('<uuid:class_id>/faces/assign/', wrap(self.faces_assign), name='schools_schoolclass_faces_assign'),
            path('<uuid:class_id>/faces/rerun/', wrap(self.faces_rerun), name='schools_schoolclass_faces_rerun'),
            path('<uuid:class_id>/print-cards/', wrap(self.print_cards), name='schools_schoolclass_print_cards'),
            path('<uuid:class_id>/export.csv', wrap(self.export_csv), name='schools_schoolclass_export'),
            path('<uuid:class_id>/list.pdf', wrap(self.list_pdf), name='schools_schoolclass_list_pdf'),
        ]
        return custom + urls

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        context['can_export_workflow'] = bool(obj and can_export_workflow(request.user))
        context['can_copy_roster'] = bool(
            obj and self.has_change_permission(request, obj) and self.has_add_permission(request)
            and request.user.has_perm('schools.add_child')
        )
        context['can_add_existing_child'] = bool(
            obj and self.has_change_permission(request, obj) and request.user.has_perm('schools.add_child')
        )
        return super().render_change_form(request, context, add, change, form_url, obj)

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {**(extra_context or {}), 'can_import_workflow': workflow_delivery.can_deliver(request.user)})

    @admin.action(description='Export references and orders for local photo workflow')
    def export_workflow_action(self, request, queryset):
        if not can_export_workflow(request.user):
            raise PermissionDenied
        return workflow_export_response(queryset)

    def export_workflow(self, request, class_id):
        if not can_export_workflow(request.user):
            raise PermissionDenied
        school_class = get_object_or_404(SchoolClass, pk=class_id)
        if not self.has_view_or_change_permission(request, school_class):
            raise PermissionDenied
        return workflow_export_response(SchoolClass.objects.filter(pk=class_id))

    def new_session(self, request, class_id):
        source = get_object_or_404(SchoolClass.objects.select_related('school', 'session'), pk=class_id)
        if not (self.has_change_permission(request, source) and self.has_add_permission(request)
                and request.user.has_perm('schools.add_child')):
            raise PermissionDenied
        form = NewSessionRosterForm(request.POST if request.method == 'POST' else None, initial={'name': source.name})
        if request.method == 'POST' and form.is_valid():
            if form.cleaned_data['session'].pk == source.session_id:
                form.add_error('session', 'Choose a different photo session for the copied roster.')
            else:
                target = copy_roster(source, **form.cleaned_data)
                messages.success(request, 'Roster copied. Remove children who left and add newcomers. Package choices start empty.')
                return redirect('admin:schools_schoolclass_change', target.pk)
        return self._roster_form(request, source, form, 'New session from this class', 'Copy roster')

    def existing_child(self, request, class_id):
        school_class = get_object_or_404(SchoolClass.objects.select_related('school'), pk=class_id)
        if not (self.has_change_permission(request, school_class) and request.user.has_perm('schools.add_child')):
            raise PermissionDenied
        form = ExistingChildForm(request.POST if request.method == 'POST' else None, school_class=school_class)
        if request.method == 'POST' and form.is_valid():
            profile = form.cleaned_data['child']
            if school_class.children.filter(match_key=fold_name(profile.full_name)).exists():
                form.add_error('child', 'A child with this name is already in this roster. Check the existing entry.')
            else:
                Child.objects.create(school_class=school_class, profile=profile,
                                     first_name=profile.first_name, last_name=profile.last_name)
                messages.success(request, 'Existing child added with the same parent link and PIN.')
                return redirect('admin:schools_schoolclass_change', school_class.pk)
        return self._roster_form(request, school_class, form, 'Add an existing child', 'Add to this roster')

    def _roster_form(self, request, school_class, form, title, submit_label):
        return TemplateResponse(request, 'admin/schools/schoolclass/roster_form.html', {
            **self.admin_site.each_context(request), 'opts': self.model._meta,
            'school_class': school_class, 'form': form, 'title': title, 'submit_label': submit_label,
            'can_add_session': request.user.has_perm('schools.add_photosession'),
        })

    # --- bulk upload ------------------------------------------------------
    def bulk_upload(self, request, class_id=None):
        if not (self.has_change_permission(request) or self.has_add_permission(request)):
            raise PermissionDenied
        preselected = get_object_or_404(SchoolClass, pk=class_id) if class_id else None

        if request.method == 'POST':
            school_class = self._resolve_class_from_post(request)
            if school_class is None:
                messages.error(request, 'Choose a class (or type a name for a new one).')
                return _upload_response(request, request.path)

            refs = [f for f in request.FILES.getlist('references') if _is_image(f)]
            photos = [f for f in request.FILES.getlist('images') if _is_image(f)]
            skipped = len(request.FILES.getlist('references')) + len(request.FILES.getlist('images')) - len(refs) - len(photos)

            if not refs and not photos:
                messages.error(request, 'Select reference faces and/or class photos.')
                return _upload_response(request, request.path)

            children_by_key = {c.match_key: c for c in school_class.children.all()}
            created_children = []
            for f in refs:
                existed = fold_name(f.name) in children_by_key
                child = _child_from_reference_name(school_class, f.name, children_by_key)
                if not existed:
                    created_children.append(child.full_name)
                FaceReference.objects.create(child=child, image=f)

            for f in photos:
                ClassPhoto.objects.create(school_class=school_class, image=f)

            parts = []
            if refs:
                parts.append(f"{len(refs)} reference face(s)")
            if created_children:
                parts.append(f"created {len(created_children)} child(ren): {', '.join(created_children[:15])}"
                             + ('…' if len(created_children) > 15 else ''))
            if photos:
                parts.append(f"{len(photos)} photo(s) with web + thumb variants")
            messages.success(request, f'Uploaded to "{school_class}": ' + '; '.join(parts) + '.')
            if skipped:
                messages.warning(request, f'Skipped {skipped} non-image file(s).')

            if request.POST.get('run_faces', 'on') == 'on' and (photos or refs):
                start_face_job(school_class, reset=bool(refs))
                messages.info(request, 'Face matching started in the background.')
            return _upload_response(request, reverse('admin:schools_schoolclass_faces', args=[school_class.pk]))

        schools = School.objects.prefetch_related(Prefetch(
            'classes', queryset=SchoolClass.objects.select_related('school', 'session'),
        )).order_by('-season', 'name')
        context = {
            **self.admin_site.each_context(request),
            'title': f'Upload photos — {preselected}' if preselected else 'Bulk upload',
            'sessions': PhotoSession.objects.all(),
            'can_upload_photos': request.user.has_perm('schools.add_classphoto'),
            'can_upload_references': request.user.has_perm('schools.add_facereference'),
            'opts': self.model._meta,
            'schools': schools,
            'preselected': preselected,
            'face_available': face_engine.available(),
            'face_reason': face_engine.unavailable_reason(),
        }
        return TemplateResponse(request, 'admin/schools/schoolclass/bulk_upload.html', context)

    def _resolve_class_from_post(self, request):
        class_id = request.POST.get('class_id', '').strip()
        if class_id:
            try:
                return SchoolClass.objects.get(pk=uuid.UUID(class_id))
            except (SchoolClass.DoesNotExist, ValueError):
                return None
        school_id = request.POST.get('school_id', '').strip()
        new_name = request.POST.get('new_class_name', '').strip()
        if school_id and new_name:
            if not self.has_add_permission(request):
                raise PermissionDenied
            try:
                session = PhotoSession.objects.filter(pk=int(request.POST.get('session_id', ''))).first()
                school_id = int(school_id)
            except (ValueError, TypeError):
                return None
            if not session:
                return None
            school = School.objects.filter(pk=school_id).first()
            if not school:
                return None
            return SchoolClass.objects.create(
                school=school, name=new_name, session=session,
                teacher_name=request.POST.get('new_teacher_name', '').strip(),
                teacher_phone=request.POST.get('new_teacher_phone', '').strip(),
            )
        return None

    # --- faces ------------------------------------------------------------
    def faces_page(self, request, class_id):
        school_class = get_object_or_404(SchoolClass.objects.select_related('school'), pk=class_id)
        job = school_class.face_jobs.first()

        children = list(
            school_class.children.annotate(photo_total=Count('photos', distinct=True)).order_by('last_name', 'first_name')
        )
        for child in children:
            child.sample_thumbs = [p.thumb.url for p in child.photos.filter(thumb__isnull=False).exclude(thumb='')[:4]]

        photos = (
            school_class.photos.prefetch_related('matches__child')
            .annotate(_match_count=Count('matches', distinct=True))
            .order_by('-id')
        )
        low_ids = PhotoMatch.objects.filter(
            photo__school_class=school_class, source=PhotoMatch.SOURCE_FACE, confidence__lt=LOW_CONFIDENCE,
        ).values('photo_id')
        groups = {
            'unmatched': photos.filter(_match_count=0),
            'low': photos.filter(pk__in=low_ids),
            'assigned': photos.filter(_match_count__gt=0).exclude(pk__in=low_ids),
        }
        review_filter = request.GET.get('status', 'all')
        page = Paginator(groups.get(review_filter, photos), 48).get_page(request.GET.get('page'))
        page_photos = list(page.object_list)
        unmatched = [photo for photo in page_photos if photo._match_count == 0]
        low_conf = [photo for photo in page_photos if photo._match_count and any(
            match.source == PhotoMatch.SOURCE_FACE and match.confidence < LOW_CONFIDENCE
            for match in photo.matches.all()
        )]
        matched = [photo for photo in page_photos if photo._match_count and photo not in low_conf]

        context = {
            **self.admin_site.each_context(request),
            'title': f'Face review — {school_class}',
            'opts': self.model._meta,
            'school_class': school_class,
            'job': job,
            'job_active': bool(job and job.is_active),
            'children': children,
            'children_json': json.dumps([{'id': str(c.id), 'name': c.full_name} for c in children]),
            'unmatched': unmatched,
            'low_conf': low_conf,
            'matched': matched,
            'total_photos': photos.count(),
            'unprocessed': school_class.photos.filter(faces_processed=False).count(),
            'review_page': page,
            'review_filter': review_filter,
            'unmatched_count': groups['unmatched'].count(),
            'low_count': groups['low'].count(),
            'assigned_count': groups['assigned'].count(),
            'face_available': face_engine.available(),
            'face_reason': face_engine.unavailable_reason(),
            'low_threshold': LOW_CONFIDENCE,
            'can_upload_reference': (
                request.user.has_perm('schools.change_child')
                and request.user.has_perm('schools.add_facereference')
            ),
        }
        return TemplateResponse(request, 'admin/schools/schoolclass/faces.html', context)

    def faces_status(self, request, class_id):
        job = FaceJob.objects.filter(school_class_id=class_id).first()
        if not job:
            return JsonResponse({'status': 'none'})
        return JsonResponse({
            'status': job.status, 'total': job.total, 'processed': job.processed,
            'matched': job.matched_photos, 'unmatched': job.unmatched_photos,
            'log': job.log[-4000:],
        })

    def faces_assign(self, request, class_id):
        if request.method != 'POST':
            return HttpResponseBadRequest('POST only')
        school_class = get_object_or_404(SchoolClass, pk=class_id)
        try:
            payload = json.loads(request.body or '{}')
        except json.JSONDecodeError:
            return HttpResponseBadRequest('bad json')
        photo = get_object_or_404(ClassPhoto, pk=payload.get('photo_id'), school_class=school_class)
        mode = payload.get('mode', 'add')

        if mode == 'clear':
            photo.matches.all().delete()
        elif mode == 'remove':
            photo.matches.filter(child_id=payload.get('child_id')).delete()
        elif mode == 'all':
            for child in school_class.children.all():
                add_match(photo, child.id, PhotoMatch.SOURCE_ALL, 1.0)
        else:
            ids = payload.get('child_ids') or []
            valid = set(str(i) for i in school_class.children.filter(id__in=ids).values_list('id', flat=True))
            for cid in ids:
                if str(cid) in valid:
                    add_match(photo, cid, PhotoMatch.SOURCE_MANUAL, 1.0)
        photo.faces_processed = True
        photo.save(update_fields=['faces_processed'])
        matches = [{'child_id': str(m.child_id), 'name': m.child.full_name, 'source': m.source, 'confidence': m.confidence}
                   for m in photo.matches.select_related('child')]
        return JsonResponse({'ok': True, 'photo_id': photo.pk, 'matches': matches})

    def faces_rerun(self, request, class_id):
        school_class = get_object_or_404(SchoolClass, pk=class_id)
        if request.method == 'POST':
            start_face_job(school_class, reset=request.POST.get('reset') == '1')
            messages.info(request, 'Face matching started.')
        return redirect('admin:schools_schoolclass_faces', class_id)

    # --- print / export ---------------------------------------------------
    def print_cards(self, request, class_id):
        school_class = get_object_or_404(SchoolClass.objects.select_related('school'), pk=class_id)
        children = school_class.children.all()
        only = request.GET.get('children')
        if only:
            ids = [i for i in only.split(',') if i]
            children = children.filter(id__in=ids)
        cards = [
            {'child': c, 'qr_url': request.build_absolute_uri(c.qr_code.url) if c.qr_code else None}
            for c in children
        ]
        context = {
            'school_class': school_class,
            'cards': cards,
            'class_qr_url': request.build_absolute_uri(school_class.qr_code.url) if school_class.qr_code else None,
            'site_url': 'www.avestudio.ro',
        }
        return TemplateResponse(request, 'admin/schools/schoolclass/print_cards.html', context)

    def list_pdf(self, request, class_id):
        school_class = get_object_or_404(SchoolClass.objects.select_related('school'), pk=class_id)
        response = HttpResponse(render_class_list_pdf(school_class), content_type='application/pdf')
        disposition = 'attachment' if request.GET.get('download') == '1' else 'inline'
        response['Content-Disposition'] = f'{disposition}; filename="{class_list_filename(school_class)}"'
        return response

    def export_csv(self, request, class_id):
        school_class = get_object_or_404(SchoolClass.objects.select_related('school'), pk=class_id)
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        safe = re.sub(r'[^\w\- ]', '', f"{school_class.school.name} {school_class.name}").strip().replace(' ', '_')
        response['Content-Disposition'] = f'attachment; filename="comenzi_{safe}.csv"'
        response.write('﻿')
        writer = csv.writer(response, delimiter=';')
        prefetch_related_objects([school_class], 'session__package_offers__package__items', 'children__childpackagechoice_set')
        offers = catalog_for_class(school_class)
        writer.writerow(['Nume', 'Prenume', *[f"{offer['code']} {offer['name']} ({offer['price']} lei)" for offer in offers], 'Total lei', 'PIN album', 'Link album', 'Observații'])
        totals = {offer['id']: 0 for offer in offers}
        total_lei = 0
        for child in school_class.children.all():
            quantities = child_package_quantities(child)
            writer.writerow([child.last_name, child.first_name, *[quantities.get(offer['id'], '') for offer in offers], child.total_lei, child.pin, child.album_url, child.notes])
            for offer in offers:
                totals[offer['id']] += quantities.get(offer['id'], 0)
            total_lei += child.total_lei
        writer.writerow([])
        writer.writerow(['TOTAL', '', *[totals[offer['id']] for offer in offers], total_lei, '', '', ''])
        return response


# ---------------------------------------------------------------------------
# Child
# ---------------------------------------------------------------------------

@admin.register(Child)
class ChildAdmin(admin.ModelAdmin):
    form = ChildPackageForm
    list_display = ('last_name', 'first_name', 'school_class', 'packages_display', 'total_display',
                    'entry_index', 'created_at', 'pin_display', 'photo_count', 'album_link')
    list_filter = ('school_class__session__year', 'school_class__session', 'school_class__school',
                   ('school_class', admin.RelatedOnlyFieldListFilter),
                   ('package_choices', admin.RelatedOnlyFieldListFilter))
    search_fields = ('first_name', 'sibling_first_name', 'last_name', 'pin', 'school_class__name', 'school_class__school__name', 'package_choices__package__name', 'package_choices__code')
    list_select_related = ('school_class__school', 'school_class__session', 'profile')
    readonly_fields = ('entry_index', 'pin', 'qr_code', 'album_panel', 'match_key', 'created_at', 'session_history')
    autocomplete_fields = ('profile',)
    inlines = [FaceReferenceInline]
    actions = ['print_cards']
    change_form_template = 'admin/schools/child/change_form.html'
    fieldsets = (
        ('Child', {'fields': ('school_class', 'last_name', 'first_name', 'with_sibling', 'sibling_first_name', 'notes', 'profile')}),
        ('Order', {'fields': ('package_selection',),
                   'description': 'Enter the number of copies of each package. A and B are alternative base packages.'}),
        ('Album access', {'fields': ('album_panel', 'pin', 'qr_code', 'match_key')}),
        ('Photo sessions', {'fields': ('session_history',)}),
        ('Entry order', {'fields': ('entry_index', 'created_at')}),
    )

    def can_upload_reference(self, request, obj=None):
        return (
            self.has_change_permission(request, obj)
            and request.user.has_perm('schools.add_facereference')
        )

    def get_urls(self):
        return [
            path('<uuid:child_id>/reference-photo/',
                 self.admin_site.admin_view(self.upload_reference),
                 name='schools_child_upload_reference'),
        ] + super().get_urls()

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        context['can_upload_reference'] = bool(obj and self.can_upload_reference(request, obj))
        return super().render_change_form(request, context, add, change, form_url, obj)

    def upload_reference(self, request, child_id):
        child = get_object_or_404(self.get_queryset(request), pk=child_id)
        if not self.can_upload_reference(request, child):
            raise PermissionDenied
        form = ChildReferencePhotoForm(
            request.POST if request.method == 'POST' else None,
            request.FILES if request.method == 'POST' else None,
            child=child, initial={'person': request.GET.get('person', 'primary')},
        )
        if request.method == 'POST' and form.is_valid():
            FaceReference.objects.create(child=child, image=form.cleaned_data['reference_image'], person_key=reference_key(child, form.cleaned_data['person']))
            messages.success(request, f'Reference photo added for {child.full_name}.')
            if form.cleaned_data['run_matching']:
                start_face_job(child.school_class, reset=True)
                messages.info(request, 'Face matching started in the background.')
            return redirect('admin:schools_schoolclass_change', child.school_class_id)
        context = {
            **self.admin_site.each_context(request),
            'title': f'Reference photo — {child.full_name}',
            'opts': self.model._meta,
            'child': child,
            'form': form,
            'reference': latest_reference(child, form.data.get('person', 'primary') if form.is_bound else request.GET.get('person', 'primary')),
        }
        return TemplateResponse(request, 'admin/schools/child/reference_photo.html', context)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('childpackagechoice_set', 'school_class__session__package_offers__package__items').annotate(_photo_count=Count('photos', distinct=True))

    def packages_display(self, obj):
        return obj.packages
    packages_display.short_description = 'Packages'

    def session_history(self, obj):
        if not obj or obj._state.adding:
            return 'Save the child first.'
        return format_html('<ul>{}</ul>', format_html_join('', '<li><a href="{}">{} · {}</a> · {} photos</li>', (
            (reverse('admin:schools_child_change', args=[row.pk]), row.school_class.session_label,
             row.school_class.name, row.photo_count) for row in album_enrollments(obj)
        )))
    session_history.short_description = 'Sessions for this child'

    def total_display(self, obj):
        return f"{obj.total_lei} lei"
    total_display.short_description = 'Total'

    def pin_display(self, obj):
        return format_html('<span class="ave-pin">{}</span>', obj.pin)
    pin_display.short_description = 'PIN'

    def photo_count(self, obj):
        return obj._photo_count
    photo_count.short_description = 'Photos'
    photo_count.admin_order_field = '_photo_count'

    def album_link(self, obj):
        return format_html('<a href="{}" target="_blank" rel="noopener">Open</a>', obj.album_url)
    album_link.short_description = 'Album'

    def album_panel(self, obj):
        if not obj or not obj.pk:
            return mark_safe('<span class="ave-muted">Save first.</span>')
        return format_html(
            '<div class="ave-access-panel">'
            '<div class="ave-access-row"><span class="ave-access-label">Album URL</span>'
            '<a href="{0}" target="_blank" rel="noopener">{0}</a></div>'
            '<div class="ave-access-row"><span class="ave-access-label">PIN</span><span class="ave-pin">{1}</span></div>'
            '{2}</div>',
            obj.album_url, obj.pin,
            format_html('<img src="{}" class="ave-qr" alt="QR" />', obj.qr_code.url) if obj.qr_code else '',
        )
    album_panel.short_description = 'Album access'

    def print_cards(self, request, queryset):
        by_class = {}
        for child in queryset:
            by_class.setdefault(child.school_class_id, []).append(str(child.id))
        if len(by_class) != 1:
            self.message_user(request, 'Select children from a single class.', level=messages.ERROR)
            return None
        class_id, ids = next(iter(by_class.items()))
        url = reverse('admin:schools_schoolclass_print_cards', args=[class_id]) + '?children=' + ','.join(ids)
        return redirect(url)
    print_cards.short_description = 'Print QR + PIN cards for selected children'


# ---------------------------------------------------------------------------
# Photos
# ---------------------------------------------------------------------------

@admin.register(ClassPhoto)
class ClassPhotoAdmin(admin.ModelAdmin):
    list_display = ('thumbnail', 'filename', 'school_class', 'children_display', 'faces_processed', 'created_at')
    list_filter = ('school_class__school', 'school_class', 'faces_processed')
    search_fields = ('image', 'school_class__name')
    list_select_related = ('school_class',)
    readonly_fields = ('preview', 'web', 'thumb', 'width', 'height', 'created_at')
    fields = ('school_class', 'image', 'preview', 'web', 'thumb', 'width', 'height', 'faces_processed', 'created_at')
    inlines = [PhotoMatchInline]
    list_per_page = 60

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('matches__child')

    def thumbnail(self, obj):
        src = obj.thumb.url if obj.thumb else (obj.image.url if obj.image else '')
        return format_html('<img src="{}" class="ave-thumb ave-thumb-sm" loading="lazy" alt="" />', src) if src else '-'
    thumbnail.short_description = ''

    def children_display(self, obj):
        names = [m.child.full_name for m in obj.matches.all()]
        return ', '.join(names) if names else mark_safe('<span class="ave-muted">unassigned</span>')
    children_display.short_description = 'Children'

    def preview(self, obj):
        if obj.pk and obj.web:
            return format_html('<img src="{}" class="ave-preview" alt="" />', obj.web.url)
        return '-'


@admin.register(FaceJob)
class FaceJobAdmin(admin.ModelAdmin):
    list_display = ('id', 'school_class', 'status', 'processed', 'total', 'matched_photos', 'unmatched_photos', 'created_at')
    list_filter = ('status',)
    readonly_fields = [f.name for f in FaceJob._meta.fields]


class PackageItemInline(admin.TabularInline):
    model = PackageItem
    extra = 0
    fields = ('quantity', 'name', 'format', 'sort_order')


class PackageSessionInline(admin.TabularInline):
    model = SessionPackage
    fk_name = 'package'
    formset = SessionPackageFormSet
    extra = 0
    autocomplete_fields = ('session',)
    fields = ('session', 'code', 'sort_order', 'is_active', 'list_price', 'new_price', 'returning_price')


@admin.register(PhotoPackage)
class PhotoPackageAdmin(admin.ModelAdmin):
    list_display = ('name', 'kind', 'new_price', 'returning_price', 'list_price', 'digital_included', 'is_active')
    list_filter = ('kind', 'is_active', 'digital_included')
    search_fields = ('name', 'description')
    inlines = [PackageItemInline, PackageSessionInline]
    readonly_fields = ('created_at',)
    fieldsets = (
        ('Package', {'fields': ('name', 'kind', 'description', 'digital_included', 'image', 'is_active')}),
        ('Catalog prices (lei)', {'fields': ('list_price', 'new_price', 'returning_price')}),
        ('Record', {'fields': ('created_at',)}),
    )


class SessionPackageInline(admin.TabularInline):
    model = SessionPackage
    formset = SessionPackageFormSet
    extra = 0
    autocomplete_fields = ('package',)
    fields = ('code', 'package', 'sort_order', 'is_active', 'list_price', 'new_price', 'returning_price')


@admin.register(PhotoSession)
class PhotoSessionAdmin(admin.ModelAdmin):
    list_display = ('name', 'year', 'date', 'offer_start', 'offer_end', 'package_count')
    list_filter = ('year',)
    search_fields = ('name',)
    inlines = [SessionPackageInline]
    fields = ('name', 'year', 'date', 'offer_start', 'offer_end')

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_package_count=Count('package_offers', distinct=True))

    @admin.display(description='Packages')
    def package_count(self, obj):
        return obj._package_count


@admin.register(ChildProfile)
class ChildProfileAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'session_count', 'parent_album')
    search_fields = ('first_name', 'last_name', 'id', 'enrollments__school_class__school__name')
    list_filter = ('enrollments__school_class__school', 'enrollments__school_class__session__year')
    readonly_fields = ('id', 'pin', 'parent_album', 'session_history', 'created_at')
    fields = ('first_name', 'last_name', 'parent_album', 'pin', 'session_history', 'id', 'created_at')

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_sessions=Count('enrollments', distinct=True))

    @admin.display(description='Sessions')
    def session_count(self, obj):
        return obj._sessions

    @admin.display(description='Parent album')
    def parent_album(self, obj):
        if not obj or obj._state.adding:
            return 'Save first.'
        return format_html('<a href="{}" target="_blank" rel="noopener">Open album</a>', obj.album_url)

    @admin.display(description='Photo sessions')
    def session_history(self, obj):
        if not obj or obj._state.adding:
            return 'Save first.'
        return format_html('<ul>{}</ul>', format_html_join('', '<li><a href="{}">{} · {}</a></li>', (
            (reverse('admin:schools_child_change', args=[row.pk]), row.school_class.session_label,
             row.school_class.name)
            for row in obj.enrollments.select_related('school_class__session', 'school_class__school')
        )))
