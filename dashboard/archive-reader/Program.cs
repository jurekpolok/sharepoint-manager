using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.Online.SharePoint.TenantAdministration;
using Microsoft.SharePoint.Client;

if (args.Length != 1 || !Regex.IsMatch(args[0], "^[a-z0-9][a-z0-9-]*$"))
    return 2;

var token = Console.ReadLine();
if (string.IsNullOrWhiteSpace(token))
    return 2;

try
{
    using var context = new ClientContext($"https://{args[0]}-admin.sharepoint.com");
    context.RequestTimeout = 30_000;
    context.ExecutingWebRequest += (_, request) =>
        request.WebRequestExecutor.RequestHeaders["Authorization"] = $"Bearer {token}";
    var tenant = new Tenant(context);
    var inventory = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

    ReadSites(SPContainerArchiveStatusFilterProperties.Archived, "inventoryArchived");
    ReadSites(SPContainerArchiveStatusFilterProperties.Reactivating, "inventoryReactivating");
    Console.WriteLine(JsonSerializer.Serialize(inventory));
    return 0;

    void ReadSites(SPContainerArchiveStatusFilterProperties status, string inventoryStatus)
    {
        var cursor = "";
        var seen = new HashSet<string>();
        do
        {
            if (!seen.Add(cursor))
                throw new InvalidOperationException("SharePoint returned a repeated page cursor.");

            var filter = new SPOSitePropertiesEnumerableFilter
            {
                ArchiveStatus = status.ToString(),
                IncludePersonalSite = PersonalSiteFilter.Exclude,
                IncludeDetail = true,
                // SharePoint parses a non-null cursor, and an empty one fails; the first page takes null.
                StartIndex = string.IsNullOrEmpty(cursor) ? null : cursor,
            };
            var page = tenant.GetSitePropertiesFromSharePointByFilters(filter);
            context.Load(page, result => result.NextStartIndexFromSharePoint,
                result => result.Include(site => site.Url, site => site.ArchiveStatus));
            context.ExecuteQuery();

            foreach (var site in page)
            {
                var actualStatus = site.ArchiveStatus.ToString();
                var matches = status == SPContainerArchiveStatusFilterProperties.Archived
                    ? actualStatus is "RecentlyArchived" or "FullyArchived" or "Archived"
                    : actualStatus == "Reactivating";
                if (!matches || !inventory.TryAdd(site.Url, inventoryStatus))
                    throw new InvalidOperationException("SharePoint returned an inconsistent archive inventory.");
            }
            cursor = page.NextStartIndexFromSharePoint;
        } while (!string.IsNullOrEmpty(cursor));
    }
}
catch (Exception error)
{
    // Admin responses can contain site metadata. Report the exception type, and for a SharePoint error its
    // type and code and a message with URLs removed and only plain characters kept.
    var report = error.GetType().Name;
    if (error is ServerException server)
    {
        var message = Regex.Replace(server.Message ?? "", @"\S*://\S*|\S+\.sharepoint\.com\S*", "<url>");
        message = Regex.Replace(message, @"[^A-Za-z0-9 .,:;'()<>_-]", " ");
        report += $"|{server.ServerErrorTypeName}|{server.ServerErrorCode}|{(message.Length > 200 ? message[..200] : message)}";
    }
    Console.Error.WriteLine(report);
    return 1;
}
