from django.urls import path
from .views import (
    LabDetailView,
    LabBadgeDownloadView,
    LabBadgeEmbedView,
    TrackLabAnalyticsEventView,
    CreateRazorpayOrderView,
    PurchasePromotionalPlanView,
    PurchasePromotionalAddonView,
)

urlpatterns = [
    path('lab-detail/<slug:slug>/', LabDetailView.as_view(), name='lab-detail'),
    path('lab-detail/<uuid:pk>/', LabDetailView.as_view(), name='lab-detail-pk'),
    path('lab-badge/<slug:slug>/download/', LabBadgeDownloadView.as_view(), name='lab-badge-download'),
    path('lab-badge/<slug:slug>/embed/', LabBadgeEmbedView.as_view(), name='lab-badge-embed'),
    path('api/labs/analytics/track/', TrackLabAnalyticsEventView.as_view(), name='track-lab-analytics'),
    path('api/promotional/razorpay/create-order/', CreateRazorpayOrderView.as_view(), name='create-promotional-razorpay-order'),
    path('api/promotional/subscribe/', PurchasePromotionalPlanView.as_view(), name='purchase-promotional-plan'),
    path('api/promotional/addon-purchase/', PurchasePromotionalAddonView.as_view(), name='purchase-promotional-addon'),
]