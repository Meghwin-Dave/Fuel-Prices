from django.urls import path

from . import views

urlpatterns = [
    path("api/route/", views.RoutePlanView.as_view(), name="route-plan"),
    path("map/", views.RouteMapView.as_view(), name="route-map"),
    path("", views.RouteMapView.as_view(), name="home"),
]
