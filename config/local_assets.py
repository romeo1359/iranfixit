from __future__ import annotations

import mimetypes
from pathlib import Path

from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.http import FileResponse, Http404, HttpResponse
from django.utils._os import safe_join


def service_worker(request):
    content = r"""'use strict';
const IRANFIXIT_LEGACY_APP_CACHE_PREFIX = 'iranfixit-app-';

self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', event => event.waitUntil((async () => {
  // Remove page/static caches created by the retired reception cache layer.
  const keys = await caches.keys();
  await Promise.all(keys.filter(key => key.startsWith(IRANFIXIT_LEGACY_APP_CACHE_PREFIX)).map(key => caches.delete(key)));
  await self.clients.claim();
})()));
const IRANFIXIT_CHAT_PREF_CACHE = 'iranfixit-chat-preferences-v1';
const IRANFIXIT_CHAT_PREF_KEY = '/__iranfixit_chat_preferences__';
let iranfixitChatPrefs = {sound: true, vibration: false, desktop: true};
async function loadIranfixitChatPrefs() {
  try {
    const cache = await caches.open(IRANFIXIT_CHAT_PREF_CACHE);
    const response = await cache.match(IRANFIXIT_CHAT_PREF_KEY);
    if (response) iranfixitChatPrefs = Object.assign({}, iranfixitChatPrefs, await response.json());
  } catch (_) {}
  return iranfixitChatPrefs;
}
async function saveIranfixitChatPrefs(preferences) {
  iranfixitChatPrefs = Object.assign({}, iranfixitChatPrefs, preferences || {});
  try {
    const cache = await caches.open(IRANFIXIT_CHAT_PREF_CACHE);
    await cache.put(
      IRANFIXIT_CHAT_PREF_KEY,
      new Response(JSON.stringify(iranfixitChatPrefs), {headers: {'Content-Type': 'application/json'}})
    );
  } catch (_) {}
}
self.addEventListener('message', event => {
  const data = event.data || {};
  if (data.type === 'iranfixit-chat-preferences') event.waitUntil(saveIranfixitChatPrefs(data.preferences));
});

self.addEventListener('push', event => {
  event.waitUntil((async () => {
    let data = {};
    try { data = event.data ? event.data.json() : {}; } catch (_) { data = {body: event.data ? event.data.text() : ''}; }
    const title = String(data.title || 'اعلان ایران فیکسیت');
    const isChat = String(data.tag || '').startsWith('iranfixit-part_chat');
    const preferences = isChat ? await loadIranfixitChatPrefs() : iranfixitChatPrefs;
    if (isChat && preferences.desktop === false) return;
    const options = {
      body: String(data.body || ''),
      icon: data.icon || '/favicon.ico',
      badge: data.badge || '/favicon.ico',
      tag: data.tag || 'iranfixit-notification',
      renotify: true,
      dir: 'rtl',
      lang: 'fa',
      silent: isChat ? preferences.sound === false : false,
      vibrate: isChat && preferences.vibration ? [180, 80, 180] : [],
      timestamp: Date.now(),
      data: {url: data.url || '/panel/', level: data.level || 'info'},
      actions: [{action: 'open', title: 'مشاهده'}]
    };
    await self.registration.showNotification(title, options);
  })());
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const target = new URL((event.notification.data && event.notification.data.url) || '/panel/', self.location.origin).href;
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    for (const client of windows) {
      if ('focus' in client) {
        if ('navigate' in client && client.url !== target) await client.navigate(target);
        return client.focus();
      }
    }
    return self.clients.openWindow ? self.clients.openWindow(target) : undefined;
  })());
});

self.addEventListener('pushsubscriptionchange', event => {
  event.waitUntil(self.clients.matchAll({type: 'window', includeUncontrolled: true}).then(clients => {
    clients.forEach(client => client.postMessage({type: 'iranfixit-push-subscription-change'}));
  }));
});
"""
    content = content.replace("__APP_VERSION__", str(settings.APP_VERSION))
    response = HttpResponse(content, content_type="application/javascript")
    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response["Service-Worker-Allowed"] = "/"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _file_response(path: Path, *, cache_seconds: int = 3600, private: bool = False):
    if not path.is_file():
        raise Http404("فایل پیدا نشد.")
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    response = FileResponse(path.open("rb"), content_type=content_type)
    response["Cache-Control"] = "private, no-store" if private else f"public, max-age={cache_seconds}"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def favicon(request):
    try:
        from saas.models import PlatformBrandingSetting

        setting = PlatformBrandingSetting.objects.filter(pk=1).first()
        if setting and setting.favicon and setting.favicon.name:
            file_path = Path(settings.MEDIA_ROOT) / setting.favicon.name
            return _file_response(file_path, cache_seconds=300)
    except Exception:
        # Database/schema may not be ready during the first deployment. A stable
        # fallback icon keeps browsers from caching a permanent 404/204 response.
        pass

    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect width="64" height="64" rx="16" fill="#2563eb"/>
<text x="32" y="41" text-anchor="middle" font-family="Arial,sans-serif" font-size="27" font-weight="700" fill="white">IF</text>
</svg>"""
    response = HttpResponse(svg, content_type="image/svg+xml")
    response["Cache-Control"] = "public, max-age=300"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _organization_access(user, organization_id):
    if not organization_id or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    from saas.models import Organization, OrganizationMembership

    return bool(
        Organization.objects.filter(pk=organization_id, owner=user).exists()
        or OrganizationMembership.objects.filter(
            organization_id=organization_id, user=user, status="active"
        ).exists()
    )


def _private_media_allowed(request, relative_path: str) -> bool:
    user = getattr(request, "user", None)
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True

    if relative_path.startswith("repairs/attachments/"):
        from repairs.models import RepairAttachment
        row = RepairAttachment.all_objects.select_related("repair").filter(file=relative_path).first()
        return bool(row and _organization_access(user, row.organization_id or row.repair.organization_id))
    if relative_path.startswith("support-tickets/"):
        from saas.models import SupportTicketMessage
        return SupportTicketMessage.objects.filter(attachment=relative_path, ticket__created_by=user).exists()
    if relative_path.startswith("inventory/parts/"):
        from repairs.models import InventoryPart
        row = InventoryPart.all_objects.filter(part_image=relative_path).first()
        return bool(row and _organization_access(user, row.organization_id))
    if relative_path.startswith("saas/registrations/licenses/"):
        from saas.models import AccountProfile
        return AccountProfile.objects.filter(user=user, license_image=relative_path).exists()
    if relative_path.startswith("registrations/licenses/"):
        from repairs.models import PublicRegistrationRequest
        phone = getattr(getattr(user, "saas_profile", None), "phone", "")
        return bool(phone and PublicRegistrationRequest.objects.filter(phone=phone, license_image=relative_path).exists())
    return False


def media_file(request, path):
    """Serve public media openly and private records only to authorized users."""
    try:
        resolved = Path(safe_join(settings.MEDIA_ROOT, path))
    except (ValueError, SuspiciousFileOperation):  # pragma: no cover - defensive
        raise Http404("مسیر نامعتبر است.")

    relative_path = str(path).replace("\\", "/").lstrip("/")
    # Technician profile photos are public only after a platform review.  The
    # owner and superadmins can still preview a pending/rejected upload from the
    # review/profile pages without exposing it to anonymous visitors.
    if relative_path.startswith("saas/technicians/profiles/"):
        from saas.models import AccountProfile

        row = AccountProfile.objects.select_related("user").filter(profile_image=relative_path).first()
        viewer = getattr(request, "user", None)
        can_preview = bool(
            row
            and viewer
            and getattr(viewer, "is_authenticated", False)
            and (getattr(viewer, "is_superuser", False) or row.user_id == viewer.id)
        )
        if row and (row.profile_image_status == "approved" or can_preview):
            return _file_response(
                resolved,
                cache_seconds=3600 if row.profile_image_status == "approved" else 0,
                private=row.profile_image_status != "approved",
            )
        raise Http404("فایل پیدا نشد.")

    if relative_path.startswith("blog/covers/"):
        from blog.models import Article
        from django.utils import timezone
        if Article.objects.filter(
            cover_image=relative_path, status=Article.Status.PUBLISHED,
            published_at__lte=timezone.now(), category__is_active=True, author__is_active=True,
        ).exists():
            return _file_response(resolved, cache_seconds=3600)
        raise Http404("فایل پیدا نشد.")
    if relative_path.startswith("blog/authors/"):
        from blog.models import Author
        if Author.objects.filter(image=relative_path, is_active=True).exists():
            return _file_response(resolved, cache_seconds=3600)
        raise Http404("فایل پیدا نشد.")

    public_prefixes = (
        "platform/branding/", "platform/advertisements/", "catalog/device-models/",
        "platform/announcements/",
        "workshops/logos/", "workshops/covers/", "technicians/profiles/",
    )
    if relative_path.startswith(public_prefixes):
        return _file_response(resolved, cache_seconds=3600)
    if not _private_media_allowed(request, relative_path):
        # Do not reveal whether a private file exists.
        raise Http404("فایل پیدا نشد.")
    return _file_response(resolved, cache_seconds=0, private=True)
