namespace CloudTv.Desktop;

internal static class App
{
    public static bool Verbose { get; } = Environment.GetEnvironmentVariable("CLOUDTV_TEST_VERBOSE") == "1";
    public static string StorageRoot { get; set; } = string.Empty;

    public static void Log(string message)
    {
        if (Verbose)
        {
            Console.Error.WriteLine(message);
        }
    }
}
