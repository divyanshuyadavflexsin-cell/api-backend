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
