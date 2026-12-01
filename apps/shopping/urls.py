from django.urls import path

from . import cart_views, checkout_views, list_views

urlpatterns = [
    # cart
    path("save-cart", cart_views.SaveCartView.as_view()),
    path("get-cart", cart_views.GetCartView.as_view()),
    path("get-save-for-later", cart_views.GetSaveForLaterView.as_view()),
    path("get-total-cart-count", cart_views.CartCountView.as_view()),
    path("update-cart-quantity", cart_views.UpdateCartQuantityView.as_view()),
    path("update-cart-item", cart_views.UpdateCartItemView.as_view()),
    path("delete-cart-item/<int:cart_id>", cart_views.DeleteCartItemView.as_view()),
    path("move-to-save-for-later", cart_views.MoveToSaveForLaterView.as_view()),
    path("move-save-for-later-to-cart", cart_views.MoveSaveForLaterToCartView.as_view()),
    # shopping lists
    path("shopping/list", list_views.ShoppingListView.as_view()),
    path("shopping/list/create", list_views.ShoppingListCreateView.as_view()),
    path("shopping/list/update/<int:list_id>", list_views.ShoppingListUpdateView.as_view()),
    path("shopping/list/delete/<int:list_id>", list_views.ShoppingListDeleteView.as_view()),
    path("shopping/list/product/create", list_views.ShoppingListProductCreateView.as_view()),
    path("shopping/list/product/list", list_views.ShoppingListProductListView.as_view()),
    path("shopping/list/set_comment_proirity_needs_has", list_views.SetDetailsView.as_view()),
    path("shopping/list/reorder", list_views.ReorderView.as_view()),
    path("remove_item_from_shopping_list/<int:product_id>", list_views.RemoveItemView.as_view()),
    path("remove_item_from_shopping_list/<int:product_id>/<int:list_id>", list_views.RemoveItemView.as_view()),
    path("checkout", checkout_views.CheckoutView.as_view()),
    path("payment_preview", checkout_views.PaymentPreviewView.as_view()),
    path("apply_promo_code", checkout_views.ApplyPromoView.as_view()),
]
