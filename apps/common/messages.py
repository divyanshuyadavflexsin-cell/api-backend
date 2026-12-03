# ruff: noqa: E501
"""Customer-facing messages in English and Spanish.

Laravel translated every message at request time through an unofficial Google Translate scraper (a network call per
response, and a JSON error object saved as the message when it failed). Here the Spanish text is written down once.
A message without an entry is shown in English: never an error, never a blank.
"""

ES = {
    "The username or password is incorrect. Please try again.": "El usuario o la contraseña son incorrectos. Inténtalo de nuevo.",
    "Account isn't active. Please contact user support.": "La cuenta no está activa. Contacta con el soporte.",
    "User has been created successfully. Please check you email for the verification code.": "Usuario creado con éxito. Revisa tu correo para ver el código de verificación.",
    "OTP has been verified successfully.": "El OTP se verificó con éxito.",
    "Email does not exist!": "¡El correo electrónico no existe!",
    "Your application to become a Vendor has already been submitted successfully!": "¡Su solicitud para convertirse en Proveedor ya se envió con éxito!",
    "Verification OTP has been sent to your email.": "Se ha enviado un código OTP de verificación a tu correo electrónico.",
    "Please wait a minute before asking for another code.": "Espera un minuto antes de pedir otro código.",
    "Something went wrong.": "Algo salió mal.",
    "The email has already been taken.": "El correo electrónico ya está en uso.",
    "Too many attempts. Please try again later.": "Demasiados intentos. Inténtalo más tarde.",
    "Too many codes were requested. Please try again later.": "Se pidieron demasiados códigos. Inténtalo más tarde.",
    "The mobile is not valid.": "El móvil no es válido.",
    "The email field is required.": "El campo correo electrónico es obligatorio.",
    "The email must be a valid email address.": "El correo electrónico debe ser una dirección de correo válida.",
    "The otp field is required.": "El campo OTP es obligatorio.",
    "The user id field is required.": "El campo id de usuario es obligatorio.",
    "The reset token field is required.": "El campo token de restablecimiento es obligatorio.",
    "This email is not registered with us.": "Este correo no está registrado con nosotros.",
    "Your otp does not match.": "Tu OTP no coincide.",
    "Something does not match.": "Algo no coincide.",
    "Password changed successfully, Please Login.": "Contraseña cambiada con éxito. Inicia sesión.",
    "Password has been changed successfully.": "La contraseña se cambió con éxito.",
    "Your current password does not match.": "Tu contraseña actual no coincide.",
    "The current password field is required.": "El campo contraseña actual es obligatorio.",
    "The password field is required.": "El campo contraseña es obligatorio.",
    "The password is not valid.": "La contraseña no es válida.",
    "The password must be at least 8 characters.": "La contraseña debe tener al menos 8 caracteres.",
    "The password may not be greater than 128 characters.": "La contraseña no debe superar 128 caracteres.",
    "The password confirmation does not match.": "La confirmación de contraseña no coincide.",
    "The confirm password field is required.": "El campo confirmar contraseña es obligatorio.",
    "The confirm password and password must match.": "La confirmación de contraseña y la contraseña deben coincidir.",
    "The password confirmation field is required.": "El campo confirmación de contraseña es obligatorio.",
    "Record not found.": "Registro no encontrado.",
    "User profile get successfully": "Perfil de usuario obtenido con éxito",
    "Profile has been updated successfully.": "El perfil se actualizó con éxito.",
    "Profile picture has been updated successfully.": "La foto de perfil se actualizó con éxito.",
    "This mail is already verified and saved to your account.": "Este correo ya está verificado y guardado en tu cuenta.",
    "This mail is already Taken.": "Este correo ya está en uso.",
    "OTP has been sent to your requested email address.": "Se envió un OTP al correo solicitado.",
    "OTP has been sent to your requested mobile number.": "Se envió un OTP al número de móvil solicitado.",
    "Email has been updated Succesfully. Thanks!": "El correo se actualizó con éxito. ¡Gracias!",
    "Your otp has been sent to your mobile number.": "Tu OTP se envió a tu número de móvil.",
    "Your otp has been sent to your email.": "Tu OTP se envió a tu correo electrónico.",
    "Your otp has been verified  successfully.": "Tu OTP se verificó con éxito.",
    "Your phone no. has been updated  successfully.": "Tu número de teléfono se actualizó con éxito.",
    "Your otp is incorrect.": "Tu OTP es incorrecto.",
    "Too many wrong codes. Please ask for a new code.": "Demasiados códigos incorrectos. Pide un código nuevo.",
    "Your OTP has expired.": "Tu OTP ha caducado.",
    "Address has been created successfully.": "La dirección se creó con éxito.",
    "Address has been updated successfully.": "La dirección se actualizó con éxito.",
    "Address has been deleted successfully.": "La dirección se eliminó con éxito.",
    "Address not found.": "Dirección no encontrada.",
    "Self Pickup Address has been created successfully.": "La dirección de recogida se creó con éxito.",
    "Token status changed successfully!": "¡Estado del token cambiado con éxito!",
    "Profile is editable!": "¡El perfil es editable!",
    "Authentication failed, please check and try again later!": "Error de autenticación, revisa e inténtalo más tarde.",
    "Invalid profile image URL.": "URL de imagen de perfil no válida.",
    "The file is not a valid image.": "El archivo no es una imagen válida.",
    "unique id field is required": "El campo id único es obligatorio.",
    "The unique id field is required.": "El campo id único es obligatorio.",
    "The user id field is required when unique id is not present.": "El campo id de usuario es obligatorio cuando no hay id único.",
    "The selected product id is invalid.": "El id de producto seleccionado no es válido.",
    "The selected product variants is invalid.": "La variante de producto seleccionada no es válida.",
    "The quantity must be a whole number between 1 and 9999.": "La cantidad debe ser un número entero entre 1 y 9999.",
    "Your cart is full.": "Tu carrito está lleno.",
    "Cart item not found.": "Artículo del carrito no encontrado.",
    "Save for later item not found.": "Artículo guardado para después no encontrado.",
    "Product is out of stock": "El producto está agotado",
    "Quantity has updated successfully.": "La cantidad se actualizó con éxito.",
    "Cart item has been updated successfully.": "El artículo del carrito se actualizó con éxito.",
    "Cart item has been deleted successfully.": "El artículo del carrito se eliminó con éxito.",
    "Product moved to save for later.": "Producto movido a guardar para después.",
    "Product moved to cart.": "Producto movido al carrito.",
    "Shopping list not found.": "Lista de compras no encontrada.",
    "Product not found.": "Producto no encontrado.",
    "You have reached the maximum number of lists.": "Has alcanzado el número máximo de listas.",
    "This list is full.": "Esta lista está llena.",
    "The name must be a string.": "El nombre debe ser texto.",
    "The name may not be greater than 255 characters.": "El nombre no debe superar 255 caracteres.",
    "The shopping list id must be an integer.": "El id de lista de compras debe ser un número entero.",
    "List has been created successfully.": "La lista se creó con éxito.",
    "List has been updated successfully.": "La lista se actualizó con éxito.",
    "List has been deleted successfully.": "La lista se eliminó con éxito.",
    "Product has been added into your shopping list.": "El producto se añadió a tu lista de compras.",
    "Product has been deleted successfully from Shopping list.": "El producto se eliminó con éxito de la lista de compras.",
    "Shopping list reordered successfully": "La lista de compras se reordenó con éxito",
}

FIELD_ES = {
    "first name": "nombre", "last name": "apellido", "email": "correo electrónico", "password": "contraseña",
    "gender": "género", "calling code": "código de llamada", "mobile": "móvil", "dob": "fecha de nacimiento",
    "full name": "nombre completo", "landmark": "punto de referencia", "city": "ciudad", "zip code": "código postal",
    "availablity": "disponibilidad", "receiver": "receptor", "identification no": "número de identificación",
    "receiver email": "correo del receptor", "pickup date": "fecha de recogida", "pickup to": "recogida hasta",
    "pickup from": "recogida desde", "phone number": "número de teléfono", "address id": "id de dirección",
    "otp": "OTP", "id": "id", "product id": "id de producto", "quantity": "cantidad", "price": "precio",
    "cart item id": "id de artículo del carrito", "cart id": "id del carrito", "name": "nombre",
    "shopping list id": "id de lista de compras", "priority": "prioridad", "township": "municipio", "state id": "id de estado", "country id": "id de país",
}  # fmt: skip


def language_of(raw) -> str:
    return "es" if str(raw or "").strip().lower() == "es" else "en"


def say(message: str, language: str = "en") -> str:
    """The message in the shopper's language (English when there is no translation)."""
    return ES.get(message, message) if language == "es" else message


def required(field: str, language: str = "en") -> str:
    """Laravel's "The first name field is required." / "El campo nombre es obligatorio."."""
    if language == "es":
        return f"El campo {FIELD_ES.get(field, field)} es obligatorio."
    return f"The {field} field is required."


def invalid(field: str, detail_en: str, detail_es: str, language: str = "en") -> str:
    if language == "es":
        return f"El campo {FIELD_ES.get(field, field)} {detail_es}"
    return f"The {field} {detail_en}"


# ---- storefront Phase 4: payment methods, checkout, orders ----
ES.update(
    {
        "Invalid payment method.": "Método de pago no válido.",
        "Payment method not found.": "Método de pago no encontrado.",
        "Payment method does not belong to this user.": "El método de pago no pertenece a este usuario.",
        "Stripe customer not found for this user.": "No se encontró el cliente de Stripe de este usuario.",
        "No updatable fields provided.": "No se indicó ningún dato para actualizar.",
        "Subscription not found for this user.": "No se encontró la suscripción de este usuario.",
        "Payment method updated successfully.": "El método de pago se actualizó con éxito.",
        "Payment method removed successfully.": "El método de pago se eliminó con éxito.",
        "Your default payment method updated successfully": "Tu método de pago predeterminado se actualizó con éxito",
        "Created successfully!!": "¡Creado con éxito!",
        "The payment method is invalid.": "El método de pago no es válido.",
        "The payment method id field is required when payment method is not present.": "El campo id del método de pago es obligatorio cuando no se indica el método de pago.",
        "The exp month must be between 1 and 12.": "El mes de vencimiento debe estar entre 1 y 12.",
        "The exp year is invalid.": "El año de vencimiento no es válido.",
        "The exp month and exp year must be sent together.": "El mes y el año de vencimiento deben enviarse juntos.",
        "Payments are not set up yet.": "Los pagos aún no están configurados.",
        "The payment service is not available. Please try again later.": "El servicio de pagos no está disponible. Inténtalo más tarde.",
        "Your card was declined.": "Tu tarjeta fue rechazada.",
        "Promo code has been applied successfully.": "El código promocional se aplicó con éxito.",
        "Promo code has been expired.": "El código promocional ha caducado.",
        "Your promo code is invalid.": "Tu código promocional no es válido.",
        "You can not use this promo code.": "No puedes usar este código promocional.",
        "Cart is empty, No cart item found.": "El carrito está vacío, no se encontró ningún artículo.",
        "Invalid or expired payment method. Please add your card again.": "Método de pago no válido o caducado. Añade tu tarjeta de nuevo.",
        "Please confirm the authentication!!": "¡Confirma la autenticación!",
        "Invalid PaymentIntent status": "Estado de pago no válido",
        "Payment has been completed successfully!!": "¡El pago se completó con éxito!",
        "Your cart changed. Please review and pay again.": "Tu carrito cambió. Revísalo y paga de nuevo.",
        "The order total is too low to pay by card.": "El total del pedido es demasiado bajo para pagar con tarjeta.",
        "The address id field is required.": "El campo id de dirección es obligatorio.",
        "The selected address id is invalid.": "El id de dirección seleccionado no es válido.",
        "Something went wrong": "Algo salió mal",
        "You are not authorized to Cancel": "No estás autorizado para cancelar",
        "This order can no longer be cancelled.": "Este pedido ya no se puede cancelar.",
        "The time to cancel this order has passed.": "Ya pasó el plazo para cancelar este pedido.",
        "Order has been cancelled successfully.": "El pedido se canceló con éxito.",
        "No Order Found.": "No se encontró el pedido.",
        "Invoice has been created successfully.": "La factura se creó con éxito.",
    }
)
FIELD_ES.update(
    {
        "payment method": "método de pago",
        "code": "código",
        "subtotal": "subtotal",
        "address id": "id de dirección",
    }
)

ES.update(
    {
        "Success!": "¡Éxito!",
        "User has been created successfully.": "Usuario creado con éxito.",
        "Legal Name already exists!": "¡El nombre legal ya existe!",
        "Legal Name does not exists!": "¡El nombre legal no existe!",
        "Document uploaded successfully.": "El documento se subió con éxito.",
        "Document deleted successfully.": "El documento se eliminó con éxito.",
        "Document not found.": "Documento no encontrado.",
        "Your IFSC has been verified.": "Tu código IFSC fue verificado.",
        "Your IFSC does not exist.": "Tu código IFSC no existe.",
        "Form details has been saved successfully.": "Los datos del formulario se guardaron con éxito.",
        "You have successfully registered as a seller on Pantheia.": "Te registraste con éxito como vendedor en Pantheia.",
        "Your application has been submitted and cannot be changed right now.": "Tu solicitud ya fue enviada y no se puede modificar ahora.",
        "Your account is not active. Please contact support.": "Tu cuenta no está activa. Contacta con el soporte.",
        "Please upload your identity documents.": "Sube tus documentos de identidad.",
    }
)


# ---- storefront Phase 5: store follow, reviews, memberships, notifications ----
FIELD_ES.update(
    {
        "store id": "id de tienda", "title": "título", "description": "descripción", "rating": "calificación",
        "username": "nombre de usuario", "order item id": "id del artículo del pedido",
        "recurrence id": "id de recurrencia", "payment method": "método de pago", "is deleted": "eliminado",
        "notification id": "id de notificación",
    }
)  # fmt: skip
ES.update(
    {
        "Store followed successfully": "Tienda seguida con éxito",
        "Store unfollowed successfully": "Dejaste de seguir la tienda",
        "Store not found": "Tienda no encontrada",
        "You follow the maximum number of stores.": "Sigues el número máximo de tiendas.",
        "The store id must be an integer.": "El id de tienda debe ser un número entero.",
        "The product id must be an integer.": "El id de producto debe ser un número entero.",
        "The order item id must be an integer.": "El id del artículo del pedido debe ser un número entero.",
        "The recurrence id must be an integer.": "El id de recurrencia debe ser un número entero.",
        "User did not purchase this product": "El usuario no compró este producto",
        "Product not found": "Producto no encontrado",
        "Review not found.": "Reseña no encontrada.",
        "Review has been added successfully.": "La reseña se agregó con éxito.",
        "Review has been updated successfully.": "La reseña se actualizó con éxito.",
        "The rating must be a whole number from 1 to 5.": "La calificación debe ser un número entero del 1 al 5.",
        "The title may not be greater than 255 characters.": "El título no debe superar 255 caracteres.",
        "The description may not be greater than 5000 characters.": "La descripción no debe superar 5000 caracteres.",
        "The username may not be greater than 100 characters.": "El nombre de usuario no debe superar 100 caracteres.",
        "The photo or video links are not valid.": "Los enlaces de fotos o videos no son válidos.",
        "The feature ratings are not valid.": "Las calificaciones de características no son válidas.",
        "Recurring order not found.": "Pedido recurrente no encontrado.",
        "This recurring order is already cancelled.": "Este pedido recurrente ya está cancelado.",
        "Daily recurring orders cannot be skipped.": "Los pedidos recurrentes diarios no se pueden omitir.",
        "Next order date is not available.": "La fecha del próximo pedido no está disponible.",
        "Next order is already skipped.": "El próximo pedido ya está omitido.",
        "Next order skipped successfully.": "El próximo pedido se omitió con éxito.",
        "Recurring order cancelled successfully.": "El pedido recurrente se canceló con éxito.",
        "No active membership subscription found for this item.": "No se encontró una suscripción activa para este artículo.",
        "Invalid recurrence.": "Recurrencia no válida.",
        "The quantity must be between 1 and 1000.": "La cantidad debe estar entre 1 y 1000.",
        "The quantity must be at least 1.": "La cantidad debe ser al menos 1.",
        "Membership subscription updated successfully.": "La suscripción de membresía se actualizó con éxito.",
        "Notification not found": "Notificación no encontrada",
        "Notification deleted Successfully": "Notificación eliminada con éxito",
        "Notifications updated Successfully": "Notificaciones actualizadas con éxito",
        "Get record successfully": "Registro obtenido con éxito",
    }
)  # fmt: skip
