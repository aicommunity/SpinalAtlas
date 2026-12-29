using System.Collections.Specialized;
using System.Configuration;

namespace SpinalAtlas.Setup
{
    // WinForms reads this section once, before the first window. Update the process's
    // cached settings before EnableVisualStyles without creating a temporary .config.
    internal static class DpiBootstrap
    {
        public static void Configure()
        {
            var settings = ConfigurationManager.GetSection("System.Windows.Forms.ApplicationConfigurationSection") as NameValueCollection;
            if (settings != null) settings["DpiAwareness"] = "PerMonitorV2";
        }
    }
}
