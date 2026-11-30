from django.contrib import admin
from django.urls import path, reverse
from django.utils.html import format_html

from .models import WorkflowDelivery
from . import workflow_delivery as views


@admin.register(WorkflowDelivery)
class WorkflowDeliveryAdmin(admin.ModelAdmin):
    list_display = ('batch_id', 'status', 'owner', 'created_at', 'published_at', 'review_link')
    list_filter = ('status',)
    list_display_links = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return views.can_deliver(request.user)

    def has_module_permission(self, request):
        return views.can_deliver(request.user)

    def review_link(self, obj):
        return format_html('<a href="{}">Review delivery</a>', reverse('admin:schools_workflowdelivery_review', args=[obj.pk]))

    def get_urls(self):
        wrap = self.admin_site.admin_view
        return [
            path('import/', wrap(self.import_page), name='schools_workflowdelivery_import'),
            path('<uuid:delivery_id>/review/', wrap(self.review_page), name='schools_workflowdelivery_review'),
            path('<uuid:delivery_id>/upload/<int:file_id>/', wrap(self.upload_file), name='schools_workflowdelivery_upload'),
            path('<uuid:delivery_id>/preview/<int:file_id>/', wrap(self.preview_file), name='schools_workflowdelivery_preview'),
        ] + super().get_urls()

    def import_page(self, request):
        return views.import_page(self, request)

    def review_page(self, request, delivery_id):
        return views.review_page(self, request, delivery_id)

    def upload_file(self, request, delivery_id, file_id):
        return views.upload_file(self, request, delivery_id, file_id)

    def preview_file(self, request, delivery_id, file_id):
        return views.preview_file(self, request, delivery_id, file_id)
