#include "my_application.h"

#include <flutter_linux/flutter_linux.h>
#include <handy.h>

#include "flutter/generated_plugin_registrant.h"

#ifdef NDEBUG
#define APPLICATION_FLAGS \
  G_APPLICATION_HANDLES_COMMAND_LINE | G_APPLICATION_HANDLES_OPEN
#else
#define APPLICATION_FLAGS G_APPLICATION_NON_UNIQUE
#endif

struct _MyApplication {
  GtkApplication parent_instance;
  char** dart_entrypoint_arguments;
};

G_DEFINE_TYPE(MyApplication, my_application, GTK_TYPE_APPLICATION)

static void repository_file_selected(GtkNativeDialog* dialog, gint response,
                                     gpointer user_data) {
  auto* call = FL_METHOD_CALL(user_data);
  g_autofree gchar* path = response == GTK_RESPONSE_ACCEPT
      ? gtk_file_chooser_get_filename(GTK_FILE_CHOOSER(dialog)) : nullptr;
  g_autoptr(FlValue) value = path ? fl_value_new_string(path) : fl_value_new_null();
  fl_method_call_respond_success(call, value, nullptr);
  g_object_unref(call);
  g_object_unref(dialog);
}

static void choose_repository_file(FlMethodChannel*, FlMethodCall* call,
                                   gpointer user_data) {
  if (g_strcmp0(fl_method_call_get_name(call), "choose") != 0) {
    fl_method_call_respond_not_implemented(call, nullptr);
    return;
  }
  auto* dialog = gtk_file_chooser_native_new(
      "Import DNF repositories", GTK_WINDOW(user_data), GTK_FILE_CHOOSER_ACTION_OPEN,
      "_Open", "_Cancel");
  auto* filter = gtk_file_filter_new();
  gtk_file_filter_set_name(filter, "DNF repository files");
  gtk_file_filter_add_pattern(filter, "*.repo");
  gtk_file_chooser_add_filter(GTK_FILE_CHOOSER(dialog), filter);
  gtk_file_chooser_set_local_only(GTK_FILE_CHOOSER(dialog), TRUE);
  gtk_native_dialog_set_modal(GTK_NATIVE_DIALOG(dialog), TRUE);
  g_signal_connect(dialog, "response", G_CALLBACK(repository_file_selected),
                   g_object_ref(call));
  gtk_native_dialog_show(GTK_NATIVE_DIALOG(dialog));
}

// Implements GApplication::activate.
static void my_application_activate(GApplication* application) {
  MyApplication* self = MY_APPLICATION(application);

#ifdef NDEBUG
  GList* windows = gtk_application_get_windows(GTK_APPLICATION(application));
  if (windows) {
    gtk_window_present(GTK_WINDOW(windows->data));
    return;
  }
#endif

  hdy_init();
  GtkWindow* window = GTK_WINDOW(hdy_application_window_new());
  gtk_window_set_application(window, GTK_APPLICATION(application));
  gtk_window_set_title(window, "Strata Software");
  gtk_window_set_icon_name(window, APPLICATION_ID);

  GdkGeometry geometry;

  // TODO: find better solution; set default window size based on available space
  geometry.min_width = 800 + 52;  // account for shadow from libhandy
  geometry.min_height = 600 + 52;
  gtk_window_set_geometry_hints(window, nullptr, &geometry, GDK_HINT_MIN_SIZE);

  gtk_window_set_default_size(window, 1280 + 52, 800 + 52);
  gtk_widget_show(GTK_WIDGET(window));

  g_autoptr(FlDartProject) project = fl_dart_project_new();
  fl_dart_project_set_enable_impeller(project, FALSE);
  fl_dart_project_set_dart_entrypoint_arguments(
      project, self->dart_entrypoint_arguments);

  FlView* view = fl_view_new(project);

  const GdkRGBA bg_color{};
  fl_view_set_background_color(view, &bg_color);

  gtk_widget_show(GTK_WIDGET(view));
  gtk_container_add(GTK_CONTAINER(window), GTK_WIDGET(view));

  fl_register_plugins(FL_PLUGIN_REGISTRY(view));
  g_autoptr(FlStandardMethodCodec) codec = fl_standard_method_codec_new();
  FlMethodChannel* channel = fl_method_channel_new(
      fl_engine_get_binary_messenger(fl_view_get_engine(view)),
      "strata-software/repository-file", FL_METHOD_CODEC(codec));
  fl_method_channel_set_method_call_handler(channel, choose_repository_file, window, nullptr);
  g_object_set_data_full(G_OBJECT(view), "strata-repository-channel", channel, g_object_unref);

  gtk_widget_grab_focus(GTK_WIDGET(view));
}

// Implements GApplication::local_command_line.
static gboolean my_application_local_command_line(GApplication* application,
                                                  gchar*** arguments,
                                                  int* exit_status) {
  MyApplication* self = MY_APPLICATION(application);
  // Strip out the first argument as it is the binary name.
  g_strfreev(self->dart_entrypoint_arguments);
  self->dart_entrypoint_arguments = g_strdupv(*arguments + 1);

  g_autoptr(GError) error = nullptr;
  if (!g_application_register(application, nullptr, &error)) {
    g_warning("Failed to register: %s", error->message);
    *exit_status = 1;
    return TRUE;
  }

  g_application_activate(application);
  *exit_status = 0;

  return TRUE;
}

#ifdef NDEBUG
// Implements GApplication::command_line.
static gint my_application_command_line(GApplication* application,
                                        GApplicationCommandLine* command_line) {
  g_auto(GStrv) arguments =
      g_application_command_line_get_arguments(command_line, nullptr);
  gint exit_status = 0;
  my_application_local_command_line(application, &arguments, &exit_status);
  return exit_status;
}
#endif

// Implements GObject::dispose.
static void my_application_dispose(GObject* object) {
  MyApplication* self = MY_APPLICATION(object);
  g_clear_pointer(&self->dart_entrypoint_arguments, g_strfreev);
  G_OBJECT_CLASS(my_application_parent_class)->dispose(object);
}

static void my_application_class_init(MyApplicationClass* klass) {
  G_APPLICATION_CLASS(klass)->activate = my_application_activate;
#ifdef NDEBUG
  G_APPLICATION_CLASS(klass)->command_line = my_application_command_line;
#else
  G_APPLICATION_CLASS(klass)->local_command_line =
      my_application_local_command_line;
#endif
  G_OBJECT_CLASS(klass)->dispose = my_application_dispose;
}

static void my_application_init(MyApplication* self) {}

MyApplication* my_application_new() {
  g_set_application_name("Strata Software");
  return MY_APPLICATION(g_object_new(my_application_get_type(),
                                     "application-id", APPLICATION_ID, "flags",
                                     APPLICATION_FLAGS, nullptr));
}
